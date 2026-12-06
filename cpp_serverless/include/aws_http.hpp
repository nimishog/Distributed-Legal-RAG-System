#ifndef AWS_HTTP_HPP
#define AWS_HTTP_HPP

// Minimal AWS HTTP client on libcurl, replacing aws-sdk-cpp.
//
// The serverless tier makes exactly two kinds of AWS calls:
//   * lambda:Invoke  (router -> shards)
//   * s3:GetObject   (shard cold start: load its snapshot)
// Both are plain HTTPS requests signed with SigV4. libcurl (>= 7.75) signs
// requests itself via CURLOPT_AWS_SIGV4, so the SDK -- a large source download
// and a 15-25 minute compile -- is not needed.
//
// Credentials come from the environment, which is how Lambda provides them:
// AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY and AWS_SESSION_TOKEN.

#include <map>
#include <mutex>
#include <optional>
#include <string>
#include <vector>

typedef void CURL;

struct AwsCredentials {
    std::string access_key_id;
    std::string secret_access_key;
    std::string session_token;

    static AwsCredentials from_env();
    bool valid() const { return !access_key_id.empty() && !secret_access_key.empty(); }
};

struct HttpResponse {
    long status = 0;
    std::string body;
    std::map<std::string, std::string> headers;  // lower-cased names
    std::string error;                           // non-empty on transport failure

    bool transport_ok() const { return error.empty(); }
    std::string header(const std::string& lower_name) const;
};

class AwsHttpClient {
public:
    AwsHttpClient(std::string region, long connect_timeout_ms, long timeout_ms);
    ~AwsHttpClient();
    AwsHttpClient(const AwsHttpClient&) = delete;
    AwsHttpClient& operator=(const AwsHttpClient&) = delete;

    // Sends one request. `service` empty => unsigned (used for the local
    // Lambda Runtime Interface Emulator). Thread-safe; easy handles are pooled
    // so TCP/TLS connections are reused across requests.
    HttpResponse send(const std::string& method,
                      const std::string& url,
                      const std::string& service,
                      const std::string& body,
                      const std::vector<std::string>& headers = {});

    const std::string& region() const { return region_; }

private:
    CURL* acquire();
    void release(CURL* handle);

    std::string region_;
    long connect_timeout_ms_;
    long timeout_ms_;
    std::mutex mutex_;
    std::vector<CURL*> idle_;
};

// Call once per process before any request (curl_global_init).
void aws_http_global_init();

// --- URL helpers (pure, unit-tested) ---------------------------------------

// RFC 3986 percent-encoding of everything except unreserved characters.
std::string uri_encode(const std::string& value, bool keep_slash = false);

// "http://host:port" targets are local Lambda Runtime Interface Emulators.
bool is_emulator_target(const std::string& function);

std::string lambda_invoke_url(const std::string& region, const std::string& function);
std::string s3_object_url(const std::string& bucket, const std::string& region, const std::string& key);

// --- AWS operations ---------------------------------------------------------

// Synchronous (RequestResponse) Lambda invoke. Returns the function's payload,
// or std::nullopt on transport error, timeout, non-200 status (e.g. 429
// throttling) or a function error. `error`, when given, receives the reason.
std::optional<std::string> invoke_lambda(AwsHttpClient& client,
                                         const std::string& function,
                                         const std::string& payload,
                                         std::string* error = nullptr);

// GET an object. Throws std::runtime_error on any failure.
std::string s3_get_object(AwsHttpClient& client, const std::string& bucket, const std::string& key);
std::string s3_get_object_url(AwsHttpClient& client, const std::string& url);

#endif
