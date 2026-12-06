#ifndef SIGV4_HPP
#define SIGV4_HPP

// AWS Signature Version 4, computed in-process (OpenSSL HMAC-SHA256).
//
// We sign requests ourselves instead of using libcurl's CURLOPT_AWS_SIGV4:
// older libcurl releases (e.g. 7.81 on Ubuntu 22.04) sign only a fixed set of
// headers -- leaving the session token unsigned -- and can produce signatures
// that do not match the request actually sent. Signing here makes behaviour
// identical whatever libcurl the base image ships; curl only transports.
//
// Reference: AWS "Signature Version 4 signing process" (canonical request ->
// string to sign -> derived signing key -> signature). Verified against
// botocore-generated vectors in tests/test_sigv4.cpp.

#include <ctime>
#include <map>
#include <string>
#include <utility>
#include <vector>

struct AwsCredentials {
    std::string access_key_id;
    std::string secret_access_key;
    std::string session_token;

    // Lambda provides credentials through these environment variables.
    static AwsCredentials from_env();
    bool valid() const { return !access_key_id.empty() && !secret_access_key.empty(); }
};

struct SigV4Request {
    std::string method;   // "GET", "POST", ...
    std::string host;     // exact Host header value sent: host[:port]
    std::string path;     // path as sent on the wire (already percent-encoded)
    std::string query;    // raw query string as sent, without '?' (may be empty)
    std::map<std::string, std::string> headers;  // extra headers to sign (any case)
    std::string payload;  // request body
};

struct SigV4Result {
    // Headers to add to the request (name, value), including Authorization.
    // The Host header itself is the caller's responsibility (send req.host).
    std::vector<std::pair<std::string, std::string>> headers;
    std::string authorization;
    std::string signed_headers;
    std::string canonical_request;  // exposed for diagnostics/tests
};

SigV4Result sigv4_sign(const AwsCredentials& creds,
                       const std::string& region,
                       const std::string& service,
                       const SigV4Request& req,
                       std::time_t now);

// "YYYYMMDDTHHMMSSZ" in UTC.
std::string sigv4_amz_date(std::time_t now);

std::string sha256_hex(const std::string& data);
std::string hmac_sha256(const std::string& key, const std::string& data);  // raw bytes

// RFC 3986 percent-encoding of everything except unreserved characters.
std::string uri_encode(const std::string& value, bool keep_slash = false);

// Lower-case name; trim value and collapse runs of spaces (SigV4 rules).
std::string sigv4_canonical_header_value(const std::string& value);

#endif
