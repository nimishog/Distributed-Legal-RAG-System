#include "sigv4.hpp"

#include <openssl/evp.h>
#include <openssl/hmac.h>
#include <openssl/sha.h>

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <stdexcept>

namespace {

std::string to_hex(const unsigned char* data, size_t n) {
    static const char* digits = "0123456789abcdef";
    std::string out;
    out.reserve(n * 2);
    for (size_t i = 0; i < n; ++i) {
        out.push_back(digits[data[i] >> 4]);
        out.push_back(digits[data[i] & 0x0F]);
    }
    return out;
}

std::string lower(std::string s) {
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
    return s;
}

int hex_value(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

std::string uri_decode(const std::string& s) {
    std::string out;
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '%' && i + 2 < s.size() && hex_value(s[i + 1]) >= 0 && hex_value(s[i + 2]) >= 0) {
            out.push_back(static_cast<char>(hex_value(s[i + 1]) * 16 + hex_value(s[i + 2])));
            i += 2;
        } else if (s[i] == '+') {
            out.push_back(' ');
        } else {
            out.push_back(s[i]);
        }
    }
    return out;
}

// Canonical query string: decode, re-encode strictly, sort by name then value.
std::string canonical_query(const std::string& raw) {
    if (raw.empty()) return "";
    std::vector<std::pair<std::string, std::string>> params;
    size_t start = 0;
    while (start <= raw.size()) {
        const size_t amp = raw.find('&', start);
        const std::string item = raw.substr(start, amp == std::string::npos ? std::string::npos : amp - start);
        if (!item.empty()) {
            const size_t eq = item.find('=');
            const std::string name = uri_decode(item.substr(0, eq));
            const std::string value = eq == std::string::npos ? "" : uri_decode(item.substr(eq + 1));
            params.emplace_back(uri_encode(name), uri_encode(value));
        }
        if (amp == std::string::npos) break;
        start = amp + 1;
    }
    std::sort(params.begin(), params.end());
    std::string out;
    for (const auto& [name, value] : params) {
        if (!out.empty()) out.push_back('&');
        out += name + "=" + value;
    }
    return out;
}

}  // namespace

AwsCredentials AwsCredentials::from_env() {
    auto get = [](const char* name) {
        const char* value = std::getenv(name);
        return std::string(value ? value : "");
    };
    return AwsCredentials{get("AWS_ACCESS_KEY_ID"), get("AWS_SECRET_ACCESS_KEY"), get("AWS_SESSION_TOKEN")};
}

std::string sha256_hex(const std::string& data) {
    unsigned char digest[SHA256_DIGEST_LENGTH];
    SHA256(reinterpret_cast<const unsigned char*>(data.data()), data.size(), digest);
    return to_hex(digest, sizeof(digest));
}

std::string hmac_sha256(const std::string& key, const std::string& data) {
    unsigned char out[EVP_MAX_MD_SIZE];
    unsigned int len = 0;
    if (!HMAC(EVP_sha256(), key.data(), static_cast<int>(key.size()),
              reinterpret_cast<const unsigned char*>(data.data()), data.size(), out, &len)) {
        throw std::runtime_error("HMAC-SHA256 failed");
    }
    return std::string(reinterpret_cast<const char*>(out), len);
}

std::string uri_encode(const std::string& value, bool keep_slash) {
    static const char* hex = "0123456789ABCDEF";
    std::string out;
    out.reserve(value.size());
    for (unsigned char c : value) {
        if (std::isalnum(c) || c == '-' || c == '_' || c == '.' || c == '~' || (keep_slash && c == '/')) {
            out.push_back(static_cast<char>(c));
        } else {
            out.push_back('%');
            out.push_back(hex[c >> 4]);
            out.push_back(hex[c & 0x0F]);
        }
    }
    return out;
}

std::string sigv4_canonical_header_value(const std::string& value) {
    std::string out;
    bool in_space = false;
    for (char c : value) {
        if (c == ' ' || c == '\t') {
            in_space = true;
            continue;
        }
        if (in_space && !out.empty()) out.push_back(' ');
        in_space = false;
        out.push_back(c);
    }
    return out;
}

std::string sigv4_amz_date(std::time_t now) {
    std::tm utc{};
    gmtime_r(&now, &utc);
    char buf[17];
    std::strftime(buf, sizeof(buf), "%Y%m%dT%H%M%SZ", &utc);
    return buf;
}

SigV4Result sigv4_sign(const AwsCredentials& creds,
                       const std::string& region,
                       const std::string& service,
                       const SigV4Request& req,
                       std::time_t now) {
    const std::string amz_date = sigv4_amz_date(now);
    const std::string date = amz_date.substr(0, 8);
    const std::string payload_hash = sha256_hex(req.payload);
    const bool is_s3 = service == "s3";

    SigV4Result result;
    result.headers.emplace_back("x-amz-date", amz_date);
    if (!creds.session_token.empty()) result.headers.emplace_back("x-amz-security-token", creds.session_token);
    if (is_s3) result.headers.emplace_back("x-amz-content-sha256", payload_hash);

    // Every header that will be sent (except Authorization) is signed.
    std::map<std::string, std::string> to_sign;  // sorted by lower-cased name
    for (const auto& [name, value] : req.headers) to_sign[lower(name)] = sigv4_canonical_header_value(value);
    to_sign["host"] = sigv4_canonical_header_value(req.host);
    for (const auto& [name, value] : result.headers) to_sign[name] = value;

    std::string canonical_headers;
    std::string signed_headers;
    for (const auto& [name, value] : to_sign) {
        canonical_headers += name + ":" + value + "\n";
        if (!signed_headers.empty()) signed_headers.push_back(';');
        signed_headers += name;
    }

    // Canonical URI: S3 uses the path as sent (encoded once); every other
    // service encodes each segment of the already-encoded path again.
    const std::string path = req.path.empty() ? "/" : req.path;
    const std::string canonical_uri = is_s3 ? path : uri_encode(path, /*keep_slash=*/true);

    result.canonical_request = req.method + "\n" + canonical_uri + "\n" + canonical_query(req.query) + "\n" +
                               canonical_headers + "\n" + signed_headers + "\n" + payload_hash;

    const std::string scope = date + "/" + region + "/" + service + "/aws4_request";
    const std::string string_to_sign =
        "AWS4-HMAC-SHA256\n" + amz_date + "\n" + scope + "\n" + sha256_hex(result.canonical_request);

    std::string key = hmac_sha256("AWS4" + creds.secret_access_key, date);
    key = hmac_sha256(key, region);
    key = hmac_sha256(key, service);
    key = hmac_sha256(key, "aws4_request");
    const std::string raw_signature = hmac_sha256(key, string_to_sign);
    const std::string signature =
        to_hex(reinterpret_cast<const unsigned char*>(raw_signature.data()), raw_signature.size());

    result.signed_headers = signed_headers;
    result.authorization = "AWS4-HMAC-SHA256 Credential=" + creds.access_key_id + "/" + scope +
                           ", SignedHeaders=" + signed_headers + ", Signature=" + signature;
    result.headers.emplace_back("Authorization", result.authorization);
    return result;
}
