#include "aws_http.hpp"

#include <curl/curl.h>

#include <algorithm>
#include <cctype>
#include <ctime>
#include <stdexcept>

namespace {

size_t write_body(char* data, size_t size, size_t count, void* user) {
    static_cast<std::string*>(user)->append(data, size * count);
    return size * count;
}

size_t write_header(char* data, size_t size, size_t count, void* user) {
    auto* headers = static_cast<std::map<std::string, std::string>*>(user);
    const std::string line(data, size * count);
    if (line.rfind("HTTP/", 0) == 0) {
        headers->clear();  // new response (e.g. after 100-continue)
        return size * count;
    }
    const auto colon = line.find(':');
    if (colon != std::string::npos) {
        std::string name = line.substr(0, colon);
        std::transform(name.begin(), name.end(), name.begin(),
                       [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
        std::string value = line.substr(colon + 1);
        const auto first = value.find_first_not_of(" \t");
        const auto last = value.find_last_not_of(" \t\r\n");
        value = first == std::string::npos ? "" : value.substr(first, last - first + 1);
        (*headers)[name] = value;
    }
    return size * count;
}

// Split a URL into the parts SigV4 signs, using curl's own URL parser so
// the signed request matches what curl sends byte for byte.
struct UrlParts {
    std::string host_header;  // host, plus :port when the URL names one
    std::string path;         // as sent, percent-encoded
    std::string query;        // without '?'
};

bool parse_url(const std::string& url, UrlParts& out, std::string& error) {
    CURLU* handle = curl_url();
    if (!handle) {
        error = "curl_url failed";
        return false;
    }
    bool ok = curl_url_set(handle, CURLUPART_URL, url.c_str(), 0) == CURLUE_OK;
    auto part = [&](CURLUPart which, std::string& dest, bool required) {
        char* value = nullptr;
        const CURLUcode rc = curl_url_get(handle, which, &value, 0);
        if (rc == CURLUE_OK && value) {
            dest = value;
            curl_free(value);
        } else if (required) {
            ok = false;
        }
    };
    if (ok) {
        std::string host, port;
        part(CURLUPART_HOST, host, true);
        // No CURLU_DEFAULT_PORT flag: only an explicit port is returned,
        // matching curl's own Host header for that URL.
        part(CURLUPART_PORT, port, false);
        part(CURLUPART_PATH, out.path, true);
        part(CURLUPART_QUERY, out.query, false);
        out.host_header = port.empty() ? host : host + ":" + port;
    }
    curl_url_cleanup(handle);
    if (!ok) error = "invalid URL: " + url;
    return ok;
}

}  // namespace

std::string HttpResponse::header(const std::string& lower_name) const {
    auto it = headers.find(lower_name);
    return it == headers.end() ? "" : it->second;
}

void aws_http_global_init() {
    curl_global_init(CURL_GLOBAL_DEFAULT);
}

AwsHttpClient::AwsHttpClient(std::string region, long connect_timeout_ms, long timeout_ms)
    : region_(std::move(region)), connect_timeout_ms_(connect_timeout_ms), timeout_ms_(timeout_ms) {}

AwsHttpClient::~AwsHttpClient() {
    for (CURL* handle : idle_) curl_easy_cleanup(handle);
}

CURL* AwsHttpClient::acquire() {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        if (!idle_.empty()) {
            CURL* handle = idle_.back();
            idle_.pop_back();
            // Reset options but keep the handle's connection cache, so the
            // next request reuses an open TCP/TLS connection.
            curl_easy_reset(handle);
            return handle;
        }
    }
    CURL* handle = curl_easy_init();
    if (!handle) throw std::runtime_error("curl_easy_init failed");
    return handle;
}

void AwsHttpClient::release(CURL* handle) {
    std::lock_guard<std::mutex> lock(mutex_);
    idle_.push_back(handle);
}

HttpResponse AwsHttpClient::send(const std::string& method,
                                 const std::string& url,
                                 const std::string& service,
                                 const std::string& body,
                                 const std::vector<std::string>& headers) {
    HttpResponse response;
    CURL* handle = acquire();

    curl_easy_setopt(handle, CURLOPT_URL, url.c_str());
    curl_easy_setopt(handle, CURLOPT_NOSIGNAL, 1L);  // required with threads
    curl_easy_setopt(handle, CURLOPT_CONNECTTIMEOUT_MS, connect_timeout_ms_);
    curl_easy_setopt(handle, CURLOPT_TIMEOUT_MS, timeout_ms_);
    curl_easy_setopt(handle, CURLOPT_TCP_KEEPALIVE, 1L);
    curl_easy_setopt(handle, CURLOPT_WRITEFUNCTION, write_body);
    curl_easy_setopt(handle, CURLOPT_WRITEDATA, &response.body);
    curl_easy_setopt(handle, CURLOPT_HEADERFUNCTION, write_header);
    curl_easy_setopt(handle, CURLOPT_HEADERDATA, &response.headers);

    if (method == "GET") {
        curl_easy_setopt(handle, CURLOPT_HTTPGET, 1L);
    } else {
        curl_easy_setopt(handle, CURLOPT_CUSTOMREQUEST, method.c_str());
        curl_easy_setopt(handle, CURLOPT_POSTFIELDS, body.data());
        curl_easy_setopt(handle, CURLOPT_POSTFIELDSIZE_LARGE, static_cast<curl_off_t>(body.size()));
    }

    struct curl_slist* header_list = nullptr;
    // Suppress "Expect: 100-continue" round trips on POST bodies.
    header_list = curl_slist_append(header_list, "Expect:");
    for (const auto& h : headers) header_list = curl_slist_append(header_list, h.c_str());

    if (!service.empty()) {
        auto fail = [&](const std::string& reason) {
            curl_slist_free_all(header_list);
            release(handle);
            response.error = reason;
            return response;
        };
        // Read per request: Lambda may rotate credentials between sandboxes.
        const AwsCredentials creds = AwsCredentials::from_env();
        if (!creds.valid()) return fail("AWS credentials not found in environment");

        UrlParts parts;
        std::string url_error;
        if (!parse_url(url, parts, url_error)) return fail(url_error);

        SigV4Request to_sign;
        to_sign.method = method;
        to_sign.host = parts.host_header;
        to_sign.path = parts.path;
        to_sign.query = parts.query;
        to_sign.payload = body;
        for (const auto& h : headers) {
            const auto colon = h.find(':');
            if (colon == std::string::npos) continue;
            std::string value = h.substr(colon + 1);
            value.erase(0, value.find_first_not_of(" \t"));
            to_sign.headers[h.substr(0, colon)] = value;
        }
        const SigV4Result signature = sigv4_sign(creds, region_, service, to_sign, std::time(nullptr));

        // Send exactly the Host value that was signed.
        header_list = curl_slist_append(header_list, ("Host: " + parts.host_header).c_str());
        for (const auto& [name, value] : signature.headers) {
            header_list = curl_slist_append(header_list, (name + ": " + value).c_str());
        }
    }
    curl_easy_setopt(handle, CURLOPT_HTTPHEADER, header_list);

    const CURLcode rc = curl_easy_perform(handle);
    if (rc != CURLE_OK) {
        response.error = curl_easy_strerror(rc);
    } else {
        curl_easy_getinfo(handle, CURLINFO_RESPONSE_CODE, &response.status);
    }

    curl_slist_free_all(header_list);
    release(handle);
    return response;
}

bool is_emulator_target(const std::string& function) {
    return function.rfind("http://", 0) == 0;
}

std::string lambda_invoke_url(const std::string& region, const std::string& function) {
    if (is_emulator_target(function)) {
        std::string base = function;
        while (!base.empty() && base.back() == '/') base.pop_back();
        // The emulator always serves the function under the name "function".
        return base + "/2015-03-31/functions/function/invocations";
    }
    return "https://lambda." + region + ".amazonaws.com/2015-03-31/functions/" + uri_encode(function) +
           "/invocations";
}

std::string s3_object_url(const std::string& bucket, const std::string& region, const std::string& key) {
    return "https://" + bucket + ".s3." + region + ".amazonaws.com/" + uri_encode(key, /*keep_slash=*/true);
}

std::optional<std::string> invoke_lambda(AwsHttpClient& client,
                                         const std::string& function,
                                         const std::string& payload,
                                         std::string* error) {
    const bool local = is_emulator_target(function);
    HttpResponse resp = client.send("POST", lambda_invoke_url(client.region(), function), local ? "" : "lambda",
                                    payload, {"Content-Type: application/json"});
    auto fail = [&](const std::string& reason) -> std::optional<std::string> {
        if (error) *error = reason;
        return std::nullopt;
    };
    if (!resp.transport_ok()) return fail("transport: " + resp.error);
    if (resp.status != 200) {
        // e.g. 429 TooManyRequestsException when concurrency is exhausted.
        return fail("HTTP " + std::to_string(resp.status) + ": " + resp.body.substr(0, 200));
    }
    const std::string function_error = resp.header("x-amz-function-error");
    if (!function_error.empty()) return fail("function error (" + function_error + "): " + resp.body.substr(0, 200));
    return std::move(resp.body);
}

std::string s3_get_object_url(AwsHttpClient& client, const std::string& url) {
    // sigv4_sign adds x-amz-content-sha256 for the s3 service.
    HttpResponse resp = client.send("GET", url, "s3", "");
    if (!resp.transport_ok()) {
        throw std::runtime_error("GET " + url + " failed: " + resp.error);
    }
    if (resp.status != 200) {
        throw std::runtime_error("GET " + url + " returned HTTP " + std::to_string(resp.status) + ": " +
                                 resp.body.substr(0, 300));
    }
    return std::move(resp.body);
}

std::string s3_get_object(AwsHttpClient& client, const std::string& bucket, const std::string& key) {
    return s3_get_object_url(client, s3_object_url(bucket, client.region(), key));
}
