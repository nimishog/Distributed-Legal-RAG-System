#ifndef STORAGE_HPP
#define STORAGE_HPP

#include <string>
#include <vector>
#include <memory>
#include <chrono>
#include <stdexcept>
#include <nlohmann/json.hpp>

using json = nlohmann::json;

// Thrown by storage backends for caller errors (bad input, unsupported
// operation). handle_op() maps it to the INVALID_ARG protocol error code.
struct InvalidArgument : std::runtime_error {
    using std::runtime_error::runtime_error;
};

struct SearchResult {
    std::string id;
    std::string text;
    double score;
    json metadata;
};

struct InsertRequest {
    std::string id;
    std::string text;
    std::vector<float> embedding;
    json metadata;
};

struct HealthStatus {
    bool healthy;
    std::string message;
    size_t total_chunks;
    std::chrono::milliseconds latency;
};

class StorageRepository {
public:
    virtual ~StorageRepository() = default;

    virtual void insert(const std::string& id,
                        const std::string& text,
                        const std::vector<float>& embedding,
                        const json& metadata) = 0;

    virtual void batch_insert(const std::vector<InsertRequest>& requests) = 0;

    virtual std::vector<SearchResult> search(const std::vector<float>& embedding,
                                             size_t top_k,
                                             const json& filter = json::object()) = 0;

    virtual void remove(const std::vector<std::string>& ids) = 0;

    virtual HealthStatus health() = 0;
};

using StoragePtr = std::unique_ptr<StorageRepository>;

#endif