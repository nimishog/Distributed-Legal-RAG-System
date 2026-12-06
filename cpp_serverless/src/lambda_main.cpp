// Lambda entrypoint for the serverless C++ tier.
//
// One binary, two roles (env ROLE):
//   ROLE=shard   SHARD_ID=<n>
//                Loads its snapshot at init from SNAPSHOT_PATH (local file,
//                used for local testing) or s3://CORPUS_BUCKET/CORPUS_PREFIX
//                shard-<n>.bin, then serves search/health from memory.
//   ROLE=router  SHARD_FUNCTIONS=fn0,fn1,fn2
//                Scatter-gathers search requests across the shard functions
//                with synchronous lambda:Invoke calls. An entry of the form
//                http://host:port targets a Runtime Interface Emulator
//                instead (local parity testing with docker-compose).
//
// The request/response JSON is the same protocol the TCP router and database
// nodes speak, so the API gateway is agnostic to the deployment mode.

#include "lambda_core.hpp"
#include "snapshot.hpp"

#include <aws/core/Aws.h>
#include <aws/core/client/ClientConfiguration.h>
#include <aws/core/client/DefaultRetryStrategy.h>
#include <aws/lambda-runtime/runtime.h>
#include <aws/lambda/LambdaClient.h>
#include <aws/lambda/model/InvokeRequest.h>
#include <aws/s3/S3Client.h>
#include <aws/s3/model/GetObjectRequest.h>

#include <chrono>
#include <cstdlib>
#include <iostream>
#include <map>
#include <memory>
#include <sstream>
#include <string>

using aws::lambda_runtime::invocation_request;
using aws::lambda_runtime::invocation_response;

namespace {

constexpr const char* TAG = "legal-rag";

std::string env(const char* name, const std::string& fallback = "") {
    const char* value = std::getenv(name);
    return (value && *value) ? value : fallback;
}

long env_long(const char* name, long fallback) {
    const std::string value = env(name);
    return value.empty() ? fallback : std::stol(value);
}

Aws::Client::ClientConfiguration client_config(long connect_ms, long request_ms, unsigned max_connections) {
    Aws::Client::ClientConfiguration config;
    config.region = env("AWS_REGION", "ap-south-1");
    config.connectTimeoutMs = connect_ms;
    config.requestTimeoutMs = request_ms;
    config.maxConnections = max_connections;
    // No SDK-level retries: a slow or failed shard is reported as `partial`
    // by the router instead of multiplying tail latency.
    config.retryStrategy = Aws::MakeShared<Aws::Client::DefaultRetryStrategy>(TAG, 0);
    return config;
}

std::unique_ptr<InMemoryStorage> load_snapshot() {
    const auto started = std::chrono::steady_clock::now();
    const std::string shard_id = env("SHARD_ID", "0");
    const std::string local_path = env("SNAPSHOT_PATH");

    Snapshot snapshot;
    std::string source;
    if (!local_path.empty()) {
        source = local_path;
        snapshot = read_snapshot_file(local_path);
    } else {
        const std::string bucket = env("CORPUS_BUCKET");
        std::string prefix = env("CORPUS_PREFIX");
        if (bucket.empty()) throw std::runtime_error("CORPUS_BUCKET (or SNAPSHOT_PATH) is not set");
        if (!prefix.empty() && prefix.back() != '/') prefix += '/';
        const std::string key = prefix + "shard-" + shard_id + ".bin";
        source = "s3://" + bucket + "/" + key;

        Aws::S3::S3Client s3(client_config(2000, 20000, 4));
        Aws::S3::Model::GetObjectRequest request;
        request.SetBucket(bucket.c_str());
        request.SetKey(key.c_str());
        auto outcome = s3.GetObject(request);
        if (!outcome.IsSuccess()) {
            throw std::runtime_error("GetObject " + source + " failed: " +
                                     std::string(outcome.GetError().GetMessage().c_str()));
        }
        auto result = outcome.GetResultWithOwnership();
        snapshot = read_snapshot(result.GetBody());
    }

    auto storage = std::make_unique<InMemoryStorage>(std::move(snapshot));
    const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                        std::chrono::steady_clock::now() - started).count();
    std::cerr << "[INFO] shard " << shard_id << " loaded " << storage->size() << " chunks (dim "
              << storage->dim() << ") from " << source << " in " << ms << " ms" << std::endl;
    return storage;
}

int run_shard() {
    std::unique_ptr<ShardService> service;
    try {
        service = std::make_unique<ShardService>(load_snapshot());
    } catch (const std::exception& e) {
        // Keep serving so the router sees an explicit unhealthy shard rather
        // than a crash loop; the error is in the logs and in each response.
        std::cerr << "[ERROR] snapshot load failed: " << e.what() << std::endl;
        service = std::make_unique<ShardService>(std::string(e.what()));
    }
    aws::lambda_runtime::run_handler([&service](const invocation_request& req) {
        return invocation_response::success(service->handle(req.payload), "application/json");
    });
    return 0;
}

int run_router() {
    const auto shard_functions = split_csv(env("SHARD_FUNCTIONS"));
    if (shard_functions.empty()) {
        std::cerr << "[ERROR] SHARD_FUNCTIONS is empty" << std::endl;
    }
    const long timeout_ms = env_long("SHARD_TIMEOUT_MS", 2000);
    const auto config = client_config(1000, timeout_ms, static_cast<unsigned>(shard_functions.size() * 4 + 4));

    // One client for real Lambda; one per emulator endpoint (http://...).
    struct Target {
        std::shared_ptr<Aws::Lambda::LambdaClient> client;
        std::string function_name;
    };
    auto aws_client = std::make_shared<Aws::Lambda::LambdaClient>(config);
    std::map<std::string, Target> targets;
    for (const auto& entry : shard_functions) {
        if (entry.rfind("http://", 0) == 0) {
            auto local_config = config;
            local_config.endpointOverride = entry.c_str();
            local_config.scheme = Aws::Http::Scheme::HTTP;
            // The emulator serves /2015-03-31/functions/function/invocations.
            targets[entry] = Target{std::make_shared<Aws::Lambda::LambdaClient>(local_config), "function"};
        } else {
            targets[entry] = Target{aws_client, entry};
        }
    }

    InvokeFn invoke = [targets](const std::string& function_name,
                                const std::string& payload) -> std::optional<std::string> {
        const auto& target = targets.at(function_name);
        const auto& client = target.client;
        Aws::Lambda::Model::InvokeRequest request;
        request.SetFunctionName(target.function_name.c_str());
        request.SetInvocationType(Aws::Lambda::Model::InvocationType::RequestResponse);
        auto body = Aws::MakeShared<Aws::StringStream>(TAG);
        *body << payload;
        request.SetBody(body);
        request.SetContentType("application/json");

        auto outcome = client->Invoke(request);
        if (!outcome.IsSuccess()) {
            std::cerr << "[WARN] invoke " << function_name << " failed: "
                      << outcome.GetError().GetMessage() << std::endl;
            return std::nullopt;
        }
        auto result = outcome.GetResultWithOwnership();
        if (!result.GetFunctionError().empty()) {
            std::cerr << "[WARN] " << function_name << " function error: " << result.GetFunctionError() << std::endl;
            return std::nullopt;
        }
        std::stringstream ss;
        ss << result.GetPayload().rdbuf();
        return ss.str();
    };

    aws::lambda_runtime::run_handler([&](const invocation_request& req) {
        return invocation_response::success(route_request(req.payload, shard_functions, invoke),
                                            "application/json");
    });
    return 0;
}

}  // namespace

int main() {
    Aws::SDKOptions options;
    Aws::InitAPI(options);
    int rc = 1;
    {
        const std::string role = env("ROLE");
        if (role == "shard") {
            rc = run_shard();
        } else if (role == "router") {
            rc = run_router();
        } else {
            std::cerr << "[ERROR] ROLE must be 'shard' or 'router', got '" << role << "'" << std::endl;
        }
    }
    Aws::ShutdownAPI(options);
    return rc;
}
