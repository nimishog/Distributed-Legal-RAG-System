// SigV4 signer tests against reference vectors.
//
// Expected Authorization values were generated with botocore 1.35.36 (the
// AWS SDK for Python) at a fixed time, 2015-08-30T12:36:00Z, using
// botocore.auth.SigV4Auth / S3SigV4Auth on the exact same requests.
// The "get-vanilla" case is also AWS's own published SigV4 test-suite vector,
// which botocore reproduces, so the reference itself is cross-checked.

#include "sigv4.hpp"

#include <gtest/gtest.h>

namespace {

constexpr std::time_t FIXED_TIME = 1440938160;  // 2015-08-30T12:36:00Z
const char* SECRET = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY";

const AwsCredentials PLAIN{"AKIDEXAMPLE", SECRET, ""};
const AwsCredentials WITH_TOKEN{"AKIDEXAMPLE", SECRET, "session-token-example"};

std::string header(const SigV4Result& r, const std::string& name) {
    for (const auto& [n, v] : r.headers) {
        if (n == name) return v;
    }
    return "";
}

}  // namespace

TEST(SigV4Test, AmzDateFormat) {
    EXPECT_EQ(sigv4_amz_date(FIXED_TIME), "20150830T123600Z");
}

TEST(SigV4Test, AwsPublishedGetVanillaVector) {
    SigV4Request req{"GET", "example.amazonaws.com", "/", "", {}, ""};
    const auto r = sigv4_sign(PLAIN, "us-east-1", "service", req, FIXED_TIME);
    EXPECT_EQ(r.authorization,
              "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
              "SignedHeaders=host;x-amz-date, "
              "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31");
    EXPECT_EQ(header(r, "x-amz-date"), "20150830T123600Z");
    EXPECT_EQ(header(r, "x-amz-security-token"), "");  // no token, no header
}

TEST(SigV4Test, LambdaInvokeMatchesBotocore) {
    SigV4Request req{"POST",
                     "lambda.ap-south-1.amazonaws.com",
                     "/2015-03-31/functions/legal-rag-prod-shard-0/invocations",
                     "",
                     {{"Content-Type", "application/json"}},
                     R"({"op":"search","embedding":[0.1,0.2],"top_k":5})"};
    const auto r = sigv4_sign(WITH_TOKEN, "ap-south-1", "lambda", req, FIXED_TIME);
    EXPECT_EQ(r.authorization,
              "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/ap-south-1/lambda/aws4_request, "
              "SignedHeaders=content-type;host;x-amz-date;x-amz-security-token, "
              "Signature=3c0d7fd3e51373eebf6afb96593cdc6b8cfcc72f0b333389e6b303b08a2ee7e4");
    EXPECT_EQ(header(r, "x-amz-security-token"), "session-token-example");
    EXPECT_EQ(header(r, "x-amz-content-sha256"), "");  // only for s3
}

TEST(SigV4Test, LambdaInvokeByArnDoubleEncodesPath) {
    SigV4Request req{"POST",
                     "lambda.ap-south-1.amazonaws.com",
                     "/2015-03-31/functions/arn%3Aaws%3Alambda%3Aap-south-1%3A123456789012%3Afunction%3Ashard/invocations",
                     "",
                     {{"Content-Type", "application/json"}},
                     R"({"op":"health"})"};
    const auto r = sigv4_sign(WITH_TOKEN, "ap-south-1", "lambda", req, FIXED_TIME);
    EXPECT_EQ(r.authorization,
              "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/ap-south-1/lambda/aws4_request, "
              "SignedHeaders=content-type;host;x-amz-date;x-amz-security-token, "
              "Signature=8219750310719c61cc05db981d0d5de1014ff1767b13206e5ef9337e4107eae5");
    EXPECT_NE(r.canonical_request.find("arn%253Aaws%253Alambda"), std::string::npos) << r.canonical_request;
}

TEST(SigV4Test, S3GetMatchesBotocore) {
    SigV4Request req{"GET", "legal-rag-prod-corpusbucket-abc.s3.ap-south-1.amazonaws.com",
                     "/corpus/v1/shard-0.bin", "", {}, ""};
    const auto r = sigv4_sign(WITH_TOKEN, "ap-south-1", "s3", req, FIXED_TIME);
    EXPECT_EQ(r.authorization,
              "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/ap-south-1/s3/aws4_request, "
              "SignedHeaders=host;x-amz-content-sha256;x-amz-date;x-amz-security-token, "
              "Signature=6b6d5c687fe6393beed1cb6dfd83ecef20666d5bdda6a44924a10bb803833f3b");
    EXPECT_EQ(header(r, "x-amz-content-sha256"),
              "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
}

TEST(SigV4Test, HostWithExplicitPortMatchesBotocore) {
    SigV4Request req{"POST", "127.0.0.1:41234", "/2015-03-31/functions/fn/invocations", "",
                     {{"Content-Type", "application/json"}}, "{}"};
    const auto r = sigv4_sign(WITH_TOKEN, "ap-south-1", "lambda", req, FIXED_TIME);
    EXPECT_EQ(r.authorization,
              "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/ap-south-1/lambda/aws4_request, "
              "SignedHeaders=content-type;host;x-amz-date;x-amz-security-token, "
              "Signature=96b12ffe6002e64ed24146892d9c0f9c7d2dff9f1cfdc118fe3844fdcfdb9f34");
}

TEST(SigV4Test, HeaderNamesAndValuesAreCanonicalised) {
    SigV4Request a{"POST", "h", "/", "", {{"Content-Type", "  application/json  "}, {"X-Custom", "a   b\tc"}}, "x"};
    SigV4Request b{"POST", "h", "/", "", {{"content-type", "application/json"}, {"x-custom", "a b c"}}, "x"};
    const auto ra = sigv4_sign(PLAIN, "ap-south-1", "lambda", a, FIXED_TIME);
    const auto rb = sigv4_sign(PLAIN, "ap-south-1", "lambda", b, FIXED_TIME);
    EXPECT_EQ(ra.authorization, rb.authorization);
    EXPECT_EQ(ra.signed_headers, "content-type;host;x-amz-date;x-custom");
}

TEST(SigV4Test, QueryStringIsSortedAndEncoded) {
    SigV4Request a{"GET", "h", "/", "b=2&a=1&c=x%20y", {}, ""};
    SigV4Request b{"GET", "h", "/", "a=1&b=2&c=x+y", {}, ""};
    const auto ra = sigv4_sign(PLAIN, "us-east-1", "service", a, FIXED_TIME);
    const auto rb = sigv4_sign(PLAIN, "us-east-1", "service", b, FIXED_TIME);
    EXPECT_EQ(ra.authorization, rb.authorization);
    EXPECT_NE(ra.canonical_request.find("\na=1&b=2&c=x%20y\n"), std::string::npos) << ra.canonical_request;
}

TEST(SigV4Test, SignatureChangesWithPayloadAndSecret) {
    SigV4Request req{"POST", "h", "/", "", {}, "a"};
    const auto base = sigv4_sign(PLAIN, "ap-south-1", "lambda", req, FIXED_TIME).authorization;
    req.payload = "b";
    EXPECT_NE(sigv4_sign(PLAIN, "ap-south-1", "lambda", req, FIXED_TIME).authorization, base);
    AwsCredentials other = PLAIN;
    other.secret_access_key = "different";
    req.payload = "a";
    EXPECT_NE(sigv4_sign(other, "ap-south-1", "lambda", req, FIXED_TIME).authorization, base);
}

TEST(UriEncodeTest, Rfc3986) {
    EXPECT_EQ(uri_encode("a b/c+d~e", true), "a%20b/c%2Bd~e");
    EXPECT_EQ(uri_encode("a/b"), "a%2Fb");
    EXPECT_EQ(uri_encode("%3A"), "%253A");
}
