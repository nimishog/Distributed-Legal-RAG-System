// Lambda entrypoint for the serverless C++ tier.
//
// One binary, three roles (env ROLE):
//   ROLE=shard   SHARD_ID=<n>
//                Loads its snapshot at init from SNAPSHOT_PATH (local file),
//                SNAPSHOT_DIR/shard-<n>.bin (local testing), or
//                s3://CORPUS_BUCKET/CORPUS_PREFIX shard-<n>.bin, then serves
//                search/health from memory.
//   ROLE=router  SHARD_FUNCTIONS=fn0,fn1,fn2
//                Scatter-gathers search requests across the shard functions
//                with synchronous lambda:Invoke calls. An entry of the form
//                http://host:port targets a Runtime Interface Emulator
//                instead (local parity testing with docker-compose).
//   ROLE=search  LOCAL_SHARDS=0,1,2
//                Merged topology: loads every listed shard snapshot into this
//                one function and scatter-gathers across them in threads, with
//                the router's own merge code. 2 invocations per question
//                instead of 5 (see SearchTopology in infra/template.yaml).
//
// The request/response JSON is the same protocol the TCP router and database
// nodes speak, so the API gateway is agnostic to the deployment mode.

#include "aws_http.hpp"
#include "lambda_core.hpp"
#include "snapshot.hpp"

#include <aws/lambda-runtime/runtime.h>

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>

using aws::lambda_runtime::invocation_request;
using aws::lambda_runtime::invocation_response;

namespace {

std::string env(const char* name, const std::string& fallback = "") {
    const char* value = std::getenv(name);
    return (value && *value) ? value : fallback;
}

long env_long(const char* name, long fallback) {
    const std::string value = env(name);
    return value.empty() ? fallback : std::stol(value);
}

std::string region() {
    return env("AWS_REGION", "ap-south-1");
}

std::unique_ptr<InMemoryStorage> load_snapshot(const std::string& shard_id) {
    const auto started = std::chrono::steady_clock::now();
    std::string local_path = env("SNAPSHOT_PATH");
    if (local_path.empty() && !env("SNAPSHOT_DIR").empty()) {
        local_path = env("SNAPSHOT_DIR") + "/shard-" + shard_id + ".bin";
    }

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

        AwsHttpClient s3(region(), 2000, 30000);
        std::istringstream body(s3_get_object(s3, bucket, key), std::ios::binary);
        snapshot = read_snapshot(body);
    }

    auto storage = std::make_unique<InMemoryStorage>(std::move(snapshot));
    const auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                        std::chrono::steady_clock::now() - started).count();
    std::cerr << "[INFO] shard " << shard_id << " loaded " << storage->size() << " chunks (dim "
              << storage->dim() << ") from " << source << " in " << ms << " ms" << std::endl;
    return storage;
}

// Keep serving after a failed load so the router sees an explicit unhealthy
// shard rather than a crash loop; the error is in the logs and in each response.
std::unique_ptr<ShardService> make_shard_service(const std::string& shard_id) {
    try {
        return std::make_unique<ShardService>(load_snapshot(shard_id));
    } catch (const std::exception& e) {
        std::cerr << "[ERROR] shard " << shard_id << " snapshot load failed: " << e.what() << std::endl;
        return std::make_unique<ShardService>(std::string(e.what()));
    }
}

size_t replication_factor() {
    // Must match the --replication the snapshots were built with
    // (shard_builder default: 2); it decides when a search is `partial`.
    return static_cast<size_t>(std::max(1L, env_long("REPLICATION_FACTOR", 2)));
}

int run_shard() {
    auto service = make_shard_service(env("SHARD_ID", "0"));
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
    const size_t replication = replication_factor();
    // No retries: a slow or failed shard is reported as `partial` by the
    // merge step instead of multiplying tail latency. Handles are pooled, so
    // connections to the Lambda endpoint stay warm across requests.
    auto client = std::make_shared<AwsHttpClient>(region(), 1000, timeout_ms);

    InvokeFn invoke = [client](const std::string& function_name,
                               const std::string& payload) -> std::optional<std::string> {
        std::string error;
        auto result = invoke_lambda(*client, function_name, payload, &error);
        if (!result) {
            std::cerr << "[WARN] invoke " << function_name << " failed: " << error << std::endl;
        }
        return result;
    };

    aws::lambda_runtime::run_handler([&](const invocation_request& req) {
        return invocation_response::success(route_request(req.payload, shard_functions, invoke, replication),
                                            "application/json");
    });
    return 0;
}

int run_search() {
    const auto shard_ids = split_csv(env("LOCAL_SHARDS", "0,1,2"));
    LocalShards shards;
    for (const auto& id : shard_ids) shards.add(id, make_shard_service(id));
    const InvokeFn invoke = shards.invoker();
    const size_t replication = replication_factor();

    aws::lambda_runtime::run_handler([&](const invocation_request& req) {
        return invocation_response::success(route_request(req.payload, shards.names(), invoke, replication),
                                            "application/json");
    });
    return 0;
}

}  // namespace

int main() {
    aws_http_global_init();
    int rc = 1;
    {
        const std::string role = env("ROLE");
        if (role == "shard") {
            rc = run_shard();
        } else if (role == "router") {
            rc = run_router();
        } else if (role == "search") {
            rc = run_search();
        } else {
            std::cerr << "[ERROR] ROLE must be 'shard', 'router' or 'search', got '" << role << "'" << std::endl;
        }
    }
    return rc;
}
