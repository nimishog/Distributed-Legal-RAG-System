#include "lambda_core.hpp"
#include "merge.hpp"
#include "ops.hpp"
#include <future>
#include <nlohmann/json.hpp>
#include <sstream>

using json = nlohmann::json;

namespace {

std::string error_json(const std::string& code, const std::string& message) {
    return json{{"status", "error"}, {"code", code}, {"message", message}}.dump();
}

// Call every shard in parallel; result[i] is empty when shard i failed.
std::vector<std::string> fan_out(const std::vector<std::string>& shard_functions,
                                 const std::string& payload,
                                 const InvokeFn& invoke) {
    std::vector<std::future<std::optional<std::string>>> futures;
    futures.reserve(shard_functions.size());
    for (const auto& fn : shard_functions) {
        futures.push_back(std::async(std::launch::async, [&invoke, fn, &payload]() -> std::optional<std::string> {
            try {
                return invoke(fn, payload);
            } catch (...) {
                return std::nullopt;
            }
        }));
    }
    std::vector<std::string> responses(shard_functions.size());
    for (size_t i = 0; i < futures.size(); ++i) {
        auto result = futures[i].get();
        if (result) responses[i] = std::move(*result);
    }
    return responses;
}

}  // namespace

std::vector<std::string> split_csv(const std::string& csv) {
    std::vector<std::string> out;
    std::stringstream ss(csv);
    std::string item;
    while (std::getline(ss, item, ',')) {
        const auto first = item.find_first_not_of(" \t");
        const auto last = item.find_last_not_of(" \t");
        if (first == std::string::npos) continue;
        out.push_back(item.substr(first, last - first + 1));
    }
    return out;
}

std::string route_request(const std::string& raw_request,
                          const std::vector<std::string>& shard_functions,
                          const InvokeFn& invoke,
                          size_t replication) {
    json req;
    try {
        req = json::parse(raw_request);
    } catch (const json::exception&) {
        return error_json("INVALID_ARG", "Invalid JSON");
    }
    if (!req.is_object()) return error_json("INVALID_ARG", "Request must be a JSON object");
    if (shard_functions.empty()) return error_json("INTERNAL", "No shard functions configured");

    const std::string op = req.value("op", "");

    if (op == "search") {
        const auto top_k = req.value("top_k", json(10));
        if (!top_k.is_number_integer() || top_k.get<long long>() <= 0) {
            return error_json("INVALID_ARG", "top_k must be a positive integer");
        }
        if (!req.contains("embedding") || !req["embedding"].is_array() || req["embedding"].empty()) {
            return error_json("INVALID_ARG", "embedding is required");
        }
        const auto responses = fan_out(shard_functions, raw_request, invoke);
        return merge_search_results(responses, top_k.get<size_t>(), shard_functions.size(), replication);
    }

    if (op == "health") {
        const auto responses = fan_out(shard_functions, R"({"op":"health"})", invoke);
        json shards = json::array();
        size_t healthy = 0;
        for (size_t i = 0; i < responses.size(); ++i) {
            bool ok = false;
            size_t chunks = 0;
            try {
                if (!responses[i].empty()) {
                    const auto r = json::parse(responses[i]);
                    ok = r.value("healthy", false);
                    chunks = r.value("total_chunks", static_cast<size_t>(0));
                }
            } catch (const json::exception&) {
            }
            healthy += ok ? 1 : 0;
            shards.push_back({{"function", shard_functions[i]}, {"healthy", ok}, {"total_chunks", chunks}});
        }
        return json{{"status", healthy > 0 ? "ok" : "error"},
                    {"healthy", healthy > 0},
                    {"partial", healthy < shard_functions.size()},
                    {"service", "router"},
                    {"shards", shards}}
            .dump();
    }

    if (op == "insert" || op == "batch_insert" || op == "delete") {
        return error_json("INVALID_ARG",
                          "writes are not supported in serverless mode; rebuild the shard snapshots "
                          "and deploy a new CorpusVersion");
    }

    return error_json("INVALID_ARG", "Unknown operation");
}

ShardService::ShardService(std::unique_ptr<InMemoryStorage> storage) : storage_(std::move(storage)) {}

ShardService::ShardService(std::string load_error) : load_error_(std::move(load_error)) {}

std::string ShardService::handle(const std::string& raw_request) {
    if (!storage_) {
        return json{{"status", "error"},
                    {"code", "INTERNAL"},
                    {"healthy", false},
                    {"message", "snapshot not loaded: " + load_error_}}
            .dump();
    }
    return handle_request(raw_request, *storage_);
}

void LocalShards::add(const std::string& id, std::unique_ptr<ShardService> service) {
    names_.push_back("local:" + id);
    services_.push_back(std::move(service));
}

InvokeFn LocalShards::invoker() const {
    return [this](const std::string& function_name, const std::string& payload) -> std::optional<std::string> {
        for (size_t i = 0; i < names_.size(); ++i) {
            if (names_[i] == function_name) return services_[i]->handle(payload);
        }
        return std::nullopt;
    };
}
