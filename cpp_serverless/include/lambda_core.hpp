#ifndef LAMBDA_CORE_HPP
#define LAMBDA_CORE_HPP

#include "in_memory_storage.hpp"
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <vector>

// AWS-SDK-free request logic for the serverless router and shard Lambdas.
// lambda_main.cpp wires these to the Lambda runtime, S3 and lambda:Invoke;
// the unit tests drive them with fakes.

// Invoke a shard function synchronously. Returns the response payload, or
// std::nullopt on any transport error, timeout or function error.
using InvokeFn = std::function<std::optional<std::string>(const std::string& function_name,
                                                          const std::string& payload)>;

// Router role. Accepts the same protocol as the TCP router:
//   search -> scatter to every shard in parallel, merge (dedupe by id,
//             top-k, `partial` when `replication` or more shards fail, i.e.
//             when some chunk may have lost every replica)
//   health -> probe every shard
//   insert / batch_insert / delete -> INVALID_ARG: in serverless mode the
//             corpus is immutable; publish a new snapshot version instead.
std::string route_request(const std::string& raw_request,
                          const std::vector<std::string>& shard_functions,
                          const InvokeFn& invoke,
                          size_t replication = 2);

// Shard role: serves one in-memory snapshot. If the snapshot failed to load,
// every request (including health) reports the load error so the router
// marks the shard unhealthy instead of returning silently empty results.
class ShardService {
public:
    explicit ShardService(std::unique_ptr<InMemoryStorage> storage);
    explicit ShardService(std::string load_error);

    std::string handle(const std::string& raw_request);
    bool ready() const { return storage_ != nullptr; }

private:
    std::unique_ptr<InMemoryStorage> storage_;
    std::string load_error_;
};

// Merged topology (ROLE=search): every shard is held in this process, and
// route_request reaches them through an in-process InvokeFn instead of
// lambda:Invoke. Scatter-gather, merge, replication and `partial` handling
// are the same code as the fan-out router; only the transport differs. One
// question then costs 2 Lambda invocations (gateway + search) instead of 5.
class LocalShards {
public:
    // Adds a shard named "local:<id>".
    void add(const std::string& id, std::unique_ptr<ShardService> service);

    const std::vector<std::string>& names() const { return names_; }
    // Valid while this object lives. Shards are only read after startup, so
    // the parallel fan-out can call different shards concurrently.
    InvokeFn invoker() const;

private:
    std::vector<std::string> names_;
    std::vector<std::unique_ptr<ShardService>> services_;
};

// Split "a,b, c" into {"a","b","c"}, dropping empty entries.
std::vector<std::string> split_csv(const std::string& csv);

#endif
