// Tests for the libcurl-based AWS client against a local HTTP server.
//
// We cannot call AWS from unit tests, so the SigV4 checks recompute the
// signature independently (OpenSSL HMAC/SHA-256, following the AWS SigV4
// spec) from exactly what the server received, and compare it with the
// signature curl produced.

#include "aws_http.hpp"

#include <arpa/inet.h>
#include <gtest/gtest.h>
#include <netinet/in.h>
#include <openssl/hmac.h>
#include <openssl/sha.h>
#include <sys/socket.h>
#include <unistd.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <functional>
#include <map>
#include <mutex>
#include <sstream>
#include <thread>
#include <vector>

namespace {

struct Request {
    std::string method;
    std::string target;  // path + optional query
    std::map<std::string, std::string> headers;  // lower-cased names
    std::string body;
};

struct Reply {
    int status = 200;
    std::string body;
    std::vector<std::string> headers;
    int delay_ms = 0;
};

// Minimal HTTP/1.1 server: one thread per connection, keep-alive aware.
class TestServer {
public:
    explicit TestServer(std::function<Reply(const Request&)> handler) : handler_(std::move(handler)) {
        listen_fd_ = ::socket(AF_INET, SOCK_STREAM, 0);
        int opt = 1;
        setsockopt(listen_fd_, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
        addr.sin_port = 0;
        if (::bind(listen_fd_, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0 ||
            ::listen(listen_fd_, 64) != 0) {
            throw std::runtime_error("test server bind/listen failed");
        }
        socklen_t len = sizeof(addr);
        getsockname(listen_fd_, reinterpret_cast<sockaddr*>(&addr), &len);
        port_ = ntohs(addr.sin_port);
        accept_thread_ = std::thread([this] { accept_loop(); });
    }

    ~TestServer() {
        stopping_ = true;
        ::shutdown(listen_fd_, SHUT_RDWR);
        ::close(listen_fd_);
        accept_thread_.join();
        {
            std::lock_guard<std::mutex> lock(mutex_);
            for (int fd : client_fds_) ::shutdown(fd, SHUT_RDWR);
        }
        for (auto& t : conn_threads_) t.join();
    }

    std::string url(const std::string& path) const {
        return "http://127.0.0.1:" + std::to_string(port_) + path;
    }
    std::string base() const { return "http://127.0.0.1:" + std::to_string(port_); }

    std::vector<Request> requests() {
        std::lock_guard<std::mutex> lock(mutex_);
        return requests_;
    }
    int connections() const { return connections_.load(); }

private:
    void accept_loop() {
        while (!stopping_) {
            int fd = ::accept(listen_fd_, nullptr, nullptr);
            if (fd < 0) break;
            connections_++;
            std::lock_guard<std::mutex> lock(mutex_);
            client_fds_.push_back(fd);
            conn_threads_.emplace_back([this, fd] { serve(fd); });
        }
    }

    void serve(int fd) {
        std::string buffer;
        char chunk[8192];
        while (true) {
            // Read until the end of the headers.
            size_t header_end;
            while ((header_end = buffer.find("\r\n\r\n")) == std::string::npos) {
                ssize_t n = ::recv(fd, chunk, sizeof(chunk), 0);
                if (n <= 0) { ::close(fd); return; }
                buffer.append(chunk, static_cast<size_t>(n));
            }
            Request req;
            std::istringstream head(buffer.substr(0, header_end));
            std::string line;
            std::getline(head, line);
            std::istringstream request_line(line);
            request_line >> req.method >> req.target;
            while (std::getline(head, line)) {
                if (!line.empty() && line.back() == '\r') line.pop_back();
                const auto colon = line.find(':');
                if (colon == std::string::npos) continue;
                std::string name = line.substr(0, colon);
                std::transform(name.begin(), name.end(), name.begin(), ::tolower);
                std::string value = line.substr(colon + 1);
                value.erase(0, value.find_first_not_of(' '));
                req.headers[name] = value;
            }
            const size_t content_length =
                req.headers.count("content-length") ? std::stoul(req.headers["content-length"]) : 0;
            buffer.erase(0, header_end + 4);
            while (buffer.size() < content_length) {
                ssize_t n = ::recv(fd, chunk, sizeof(chunk), 0);
                if (n <= 0) { ::close(fd); return; }
                buffer.append(chunk, static_cast<size_t>(n));
            }
            req.body = buffer.substr(0, content_length);
            buffer.erase(0, content_length);

            {
                std::lock_guard<std::mutex> lock(mutex_);
                requests_.push_back(req);
            }
            const Reply reply = handler_(req);
            if (reply.delay_ms) std::this_thread::sleep_for(std::chrono::milliseconds(reply.delay_ms));

            std::string out = "HTTP/1.1 " + std::to_string(reply.status) + " X\r\nContent-Length: " +
                              std::to_string(reply.body.size()) + "\r\n";
            for (const auto& h : reply.headers) out += h + "\r\n";
            out += "\r\n" + reply.body;
            if (::send(fd, out.data(), out.size(), MSG_NOSIGNAL) < 0) { ::close(fd); return; }
        }
    }

    std::function<Reply(const Request&)> handler_;
    int listen_fd_ = -1;
    int port_ = 0;
    std::atomic<bool> stopping_{false};
    std::atomic<int> connections_{0};
    std::thread accept_thread_;
    std::mutex mutex_;
    std::vector<int> client_fds_;
    std::vector<std::thread> conn_threads_;
    std::vector<Request> requests_;
};

// --- independent SigV4 verification -----------------------------------------

std::string to_hex(const unsigned char* data, size_t n) {
    static const char* digits = "0123456789abcdef";
    std::string out;
    for (size_t i = 0; i < n; ++i) {
        out.push_back(digits[data[i] >> 4]);
        out.push_back(digits[data[i] & 0xF]);
    }
    return out;
}

std::string ref_sha256_hex(const std::string& data) {
    unsigned char digest[SHA256_DIGEST_LENGTH];
    SHA256(reinterpret_cast<const unsigned char*>(data.data()), data.size(), digest);
    return to_hex(digest, sizeof(digest));
}

std::string ref_hmac(const std::string& key, const std::string& data) {
    unsigned char out[EVP_MAX_MD_SIZE];
    unsigned int len = 0;
    HMAC(EVP_sha256(), key.data(), static_cast<int>(key.size()),
         reinterpret_cast<const unsigned char*>(data.data()), data.size(), out, &len);
    return std::string(reinterpret_cast<char*>(out), len);
}

std::string auth_field(const std::string& auth, const std::string& name) {
    const auto start = auth.find(name + "=");
    if (start == std::string::npos) return "";
    const auto value_start = start + name.size() + 1;
    const auto end = auth.find(',', value_start);
    std::string value = auth.substr(value_start, end == std::string::npos ? std::string::npos : end - value_start);
    value.erase(value.find_last_not_of(' ') + 1);
    return value;
}

std::vector<std::string> split(const std::string& s, char sep) {
    std::vector<std::string> out;
    std::stringstream ss(s);
    std::string item;
    while (std::getline(ss, item, sep)) out.push_back(item);
    return out;
}

// Returns "" when the signature is valid, otherwise the reason it is not.
std::string verify_sigv4(const Request& r, const std::string& secret) {
    auto it = r.headers.find("authorization");
    if (it == r.headers.end()) return "no Authorization header";
    const std::string& auth = it->second;
    if (auth.rfind("AWS4-HMAC-SHA256 ", 0) != 0) return "unexpected scheme: " + auth;

    const auto credential = split(auth_field(auth, "Credential"), '/');  // key/date/region/service/aws4_request
    if (credential.size() != 5) return "bad Credential";
    const std::string signed_headers = auth_field(auth, "SignedHeaders");
    const std::string signature = auth_field(auth, "Signature");

    const auto q = r.target.find('?');
    const std::string path = r.target.substr(0, q);
    const std::string query = q == std::string::npos ? "" : r.target.substr(q + 1);

    std::string canonical_headers;
    for (const auto& name : split(signed_headers, ';')) {
        auto h = r.headers.find(name);
        if (h == r.headers.end()) return "signed header missing from request: " + name;
        std::string value = h->second;
        value.erase(value.find_last_not_of(" \t") + 1);
        canonical_headers += name + ":" + value + "\n";
    }
    const auto payload_header = r.headers.find("x-amz-content-sha256");
    const std::string payload_hash =
        payload_header != r.headers.end() ? payload_header->second : ref_sha256_hex(r.body);

    const std::string canonical_request = r.method + "\n" + path + "\n" + query + "\n" + canonical_headers + "\n" +
                                          signed_headers + "\n" + payload_hash;
    const std::string amz_date = r.headers.count("x-amz-date") ? r.headers.at("x-amz-date") : "";
    if (amz_date.size() < 8) return "missing x-amz-date";
    const std::string scope = credential[1] + "/" + credential[2] + "/" + credential[3] + "/" + credential[4];
    const std::string string_to_sign =
        "AWS4-HMAC-SHA256\n" + amz_date + "\n" + scope + "\n" + ref_sha256_hex(canonical_request);

    std::string key = ref_hmac("AWS4" + secret, credential[1]);
    key = ref_hmac(key, credential[2]);
    key = ref_hmac(key, credential[3]);
    key = ref_hmac(key, "aws4_request");
    const std::string sig = ref_hmac(key, string_to_sign);
    const std::string expected = to_hex(reinterpret_cast<const unsigned char*>(sig.data()), sig.size());
    if (expected != signature) return "signature mismatch: expected " + expected + " got " + signature;
    return "";
}

const char* EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

class AwsHttpTest : public ::testing::Test {
protected:
    static void SetUpTestSuite() { aws_http_global_init(); }
    void SetUp() override {
        setenv("AWS_ACCESS_KEY_ID", "AKIDEXAMPLE", 1);
        setenv("AWS_SECRET_ACCESS_KEY", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY", 1);
        setenv("AWS_SESSION_TOKEN", "session-token-example", 1);
    }
};

}  // namespace

TEST(AwsUrlTest, LambdaInvokeUrl) {
    EXPECT_EQ(lambda_invoke_url("ap-south-1", "legal-rag-prod-shard-0"),
              "https://lambda.ap-south-1.amazonaws.com/2015-03-31/functions/legal-rag-prod-shard-0/invocations");
    EXPECT_EQ(lambda_invoke_url("ap-south-1", "arn:aws:lambda:ap-south-1:123:function:f"),
              "https://lambda.ap-south-1.amazonaws.com/2015-03-31/functions/"
              "arn%3Aaws%3Alambda%3Aap-south-1%3A123%3Afunction%3Af/invocations");
    EXPECT_EQ(lambda_invoke_url("ap-south-1", "http://lambda_shard_0:8080/"),
              "http://lambda_shard_0:8080/2015-03-31/functions/function/invocations");
}

TEST(AwsUrlTest, S3ObjectUrl) {
    EXPECT_EQ(s3_object_url("legal-rag-prod-corpusbucket-abc", "ap-south-1", "corpus/202612061200-abc1234/shard-0.bin"),
              "https://legal-rag-prod-corpusbucket-abc.s3.ap-south-1.amazonaws.com/corpus/202612061200-abc1234/shard-0.bin");
    EXPECT_EQ(uri_encode("a b/c+d", true), "a%20b/c%2Bd");
    EXPECT_EQ(uri_encode("a/b"), "a%2Fb");
}

TEST_F(AwsHttpTest, EmulatorInvokeIsUnsignedAndReturnsPayload) {
    TestServer server([](const Request&) { return Reply{200, R"({"status":"ok"})", {}}; });
    AwsHttpClient client("ap-south-1", 1000, 2000);

    std::string error;
    auto result = invoke_lambda(client, server.base(), R"({"op":"health"})", &error);
    ASSERT_TRUE(result) << error;
    EXPECT_EQ(*result, R"({"status":"ok"})");

    const auto reqs = server.requests();
    ASSERT_EQ(reqs.size(), 1u);
    EXPECT_EQ(reqs[0].method, "POST");
    EXPECT_EQ(reqs[0].target, "/2015-03-31/functions/function/invocations");
    EXPECT_EQ(reqs[0].body, R"({"op":"health"})");
    EXPECT_EQ(reqs[0].headers.at("content-type"), "application/json");
    EXPECT_EQ(reqs[0].headers.count("authorization"), 0u);
    EXPECT_EQ(reqs[0].headers.count("expect"), 0u);
}

TEST_F(AwsHttpTest, LambdaRequestCarriesValidSigV4) {
    TestServer server([](const Request&) { return Reply{200, "{}", {}}; });
    AwsHttpClient client("ap-south-1", 1000, 2000);

    const std::string payload = R"({"op":"search","embedding":[0.1,0.2],"top_k":5})";
    auto resp = client.send("POST", server.url("/2015-03-31/functions/legal-rag-prod-shard-1/invocations"),
                            "lambda", payload, {"Content-Type: application/json"});
    ASSERT_TRUE(resp.transport_ok()) << resp.error;
    ASSERT_EQ(server.requests().size(), 1u);
    const Request r = server.requests()[0];

    const std::string auth = r.headers.at("authorization");
    EXPECT_NE(auth.find("Credential=AKIDEXAMPLE/"), std::string::npos) << auth;
    EXPECT_NE(auth.find("/ap-south-1/lambda/aws4_request"), std::string::npos) << auth;
    const std::string signed_headers = auth_field(auth, "SignedHeaders");
    EXPECT_NE(signed_headers.find("host"), std::string::npos);
    EXPECT_NE(signed_headers.find("x-amz-date"), std::string::npos);
    EXPECT_NE(signed_headers.find("x-amz-security-token"), std::string::npos) << signed_headers;
    EXPECT_EQ(r.headers.at("x-amz-security-token"), "session-token-example");

    EXPECT_EQ(verify_sigv4(r, "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"), "");
}

TEST_F(AwsHttpTest, S3GetIsSignedForS3AndReturnsBinaryBody) {
    const std::string binary("RAGS\0\x01\x02\xff", 8);
    TestServer server([&](const Request&) { return Reply{200, binary, {}}; });
    AwsHttpClient client("ap-south-1", 1000, 2000);

    const std::string body = s3_get_object_url(client, server.url("/corpus/v1/shard-0.bin"));
    EXPECT_EQ(body, binary);

    const Request r = server.requests().at(0);
    EXPECT_EQ(r.method, "GET");
    EXPECT_EQ(r.target, "/corpus/v1/shard-0.bin");
    EXPECT_EQ(r.headers.at("x-amz-content-sha256"), EMPTY_SHA256);
    EXPECT_NE(r.headers.at("authorization").find("/ap-south-1/s3/aws4_request"), std::string::npos);
    const std::string signed_headers = auth_field(r.headers.at("authorization"), "SignedHeaders");
    EXPECT_NE(signed_headers.find("x-amz-content-sha256"), std::string::npos) << signed_headers;
    EXPECT_NE(signed_headers.find("x-amz-security-token"), std::string::npos) << signed_headers;
    EXPECT_EQ(verify_sigv4(r, "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"), "");
}

TEST_F(AwsHttpTest, S3ErrorStatusThrows) {
    TestServer server([](const Request&) { return Reply{403, "<Error><Code>AccessDenied</Code></Error>", {}}; });
    AwsHttpClient client("ap-south-1", 1000, 2000);
    try {
        s3_get_object_url(client, server.url("/corpus/v1/shard-0.bin"));
        FAIL() << "expected an exception";
    } catch (const std::runtime_error& e) {
        EXPECT_NE(std::string(e.what()).find("403"), std::string::npos) << e.what();
        EXPECT_NE(std::string(e.what()).find("AccessDenied"), std::string::npos) << e.what();
    }
}

TEST_F(AwsHttpTest, FunctionErrorAndThrottlingAreFailures) {
    {
        TestServer server([](const Request&) {
            return Reply{200, R"({"errorMessage":"boom"})", {"X-Amz-Function-Error: Unhandled"}};
        });
        AwsHttpClient client("ap-south-1", 1000, 2000);
        std::string error;
        EXPECT_FALSE(invoke_lambda(client, server.base(), "{}", &error));
        EXPECT_NE(error.find("function error (Unhandled)"), std::string::npos) << error;
    }
    {
        TestServer server([](const Request&) { return Reply{429, R"({"Reason":"ConcurrentInvocationLimitExceeded"})", {}}; });
        AwsHttpClient client("ap-south-1", 1000, 2000);
        std::string error;
        EXPECT_FALSE(invoke_lambda(client, server.base(), "{}", &error));
        EXPECT_NE(error.find("HTTP 429"), std::string::npos) << error;
    }
}

TEST_F(AwsHttpTest, SlowShardTimesOut) {
    TestServer server([](const Request&) { return Reply{200, "{}", {}, 600}; });
    AwsHttpClient client("ap-south-1", 1000, 150);
    const auto start = std::chrono::steady_clock::now();
    std::string error;
    EXPECT_FALSE(invoke_lambda(client, server.base(), "{}", &error));
    EXPECT_NE(error.find("transport"), std::string::npos) << error;
    EXPECT_LT(std::chrono::steady_clock::now() - start, std::chrono::milliseconds(550));
}

TEST_F(AwsHttpTest, MissingCredentialsFailWithoutSending) {
    unsetenv("AWS_ACCESS_KEY_ID");
    TestServer server([](const Request&) { return Reply{200, "{}", {}}; });
    AwsHttpClient client("ap-south-1", 1000, 2000);
    auto resp = client.send("POST", server.url("/x"), "lambda", "{}");
    EXPECT_FALSE(resp.transport_ok());
    EXPECT_NE(resp.error.find("credentials"), std::string::npos);
    EXPECT_TRUE(server.requests().empty());
}

TEST_F(AwsHttpTest, ConnectionsAreReusedAcrossRequests) {
    TestServer server([](const Request&) { return Reply{200, "{}", {}}; });
    AwsHttpClient client("ap-south-1", 1000, 2000);
    for (int i = 0; i < 5; ++i) {
        ASSERT_TRUE(invoke_lambda(client, server.base(), "{}"));
    }
    EXPECT_EQ(server.requests().size(), 5u);
    EXPECT_EQ(server.connections(), 1);
}

TEST_F(AwsHttpTest, ConcurrentInvokesAreThreadSafe) {
    TestServer server([](const Request& r) { return Reply{200, r.body, {}, 20}; });
    AwsHttpClient client("ap-south-1", 1000, 2000);
    std::vector<std::thread> threads;
    std::atomic<int> ok{0};
    for (int i = 0; i < 12; ++i) {
        threads.emplace_back([&, i] {
            const std::string payload = "{\"n\":" + std::to_string(i) + "}";
            auto result = invoke_lambda(client, server.base(), payload);
            if (result && *result == payload) ok++;
        });
    }
    for (auto& t : threads) t.join();
    EXPECT_EQ(ok.load(), 12);
}
