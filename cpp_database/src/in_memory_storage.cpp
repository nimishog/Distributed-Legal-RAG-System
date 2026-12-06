#include "in_memory_storage.hpp"
#include "vector_math.hpp"
#include <algorithm>
#include <chrono>
#include <utility>

namespace {

float dot(const float* a, const float* b, size_t n) {
#if defined(__AVX2__) || defined(__AVX__)
    float result = 0.0f;
    vector_math::dot_product_avx2(a, b, n, result);
    return result;
#else
    return vector_math::dot_product(a, b, n);
#endif
}

}  // namespace

bool json_contains(const json& metadata, const json& filter) {
    if (filter.is_object()) {
        if (!metadata.is_object()) return false;
        for (const auto& [key, value] : filter.items()) {
            auto it = metadata.find(key);
            if (it == metadata.end() || !json_contains(*it, value)) return false;
        }
        return true;
    }
    if (filter.is_array()) {
        if (!metadata.is_array()) return false;
        for (const auto& wanted : filter) {
            bool found = false;
            for (const auto& have : metadata) {
                if (json_contains(have, wanted)) {
                    found = true;
                    break;
                }
            }
            if (!found) return false;
        }
        return true;
    }
    return metadata == filter;
}

InMemoryStorage::InMemoryStorage(Snapshot snapshot) : snapshot_(std::move(snapshot)) {
    const size_t dim = snapshot_.dim;
    for (size_t i = 0; i < snapshot_.count(); ++i) {
        vector_math::normalize(snapshot_.vectors.data() + i * dim, dim);
    }
}

void InMemoryStorage::insert(const std::string&, const std::string&, const std::vector<float>&, const json&) {
    throw InvalidArgument("shard is a read-only snapshot; rebuild and publish a new corpus version");
}

void InMemoryStorage::batch_insert(const std::vector<InsertRequest>&) {
    throw InvalidArgument("shard is a read-only snapshot; rebuild and publish a new corpus version");
}

void InMemoryStorage::remove(const std::vector<std::string>&) {
    throw InvalidArgument("shard is a read-only snapshot; rebuild and publish a new corpus version");
}

std::vector<SearchResult> InMemoryStorage::search(const std::vector<float>& embedding,
                                                  size_t top_k,
                                                  const json& filter) {
    const size_t dim = snapshot_.dim;
    if (embedding.size() != dim) {
        throw InvalidArgument("embedding has " + std::to_string(embedding.size()) +
                              " dimensions, shard expects " + std::to_string(dim));
    }
    std::vector<SearchResult> results;
    if (top_k == 0 || snapshot_.count() == 0) return results;

    std::vector<float> query = embedding;
    vector_math::normalize(query);

    const bool has_filter = filter.is_object() && !filter.empty();
    std::vector<std::pair<float, size_t>> scored;
    scored.reserve(snapshot_.count());
    for (size_t i = 0; i < snapshot_.count(); ++i) {
        if (has_filter && !json_contains(snapshot_.rows[i].metadata, filter)) continue;
        scored.emplace_back(dot(query.data(), snapshot_.vectors.data() + i * dim, dim), i);
    }

    const size_t k = std::min(top_k, scored.size());
    // Highest score first; ties broken by row order for deterministic output.
    auto better = [](const std::pair<float, size_t>& a, const std::pair<float, size_t>& b) {
        return a.first > b.first || (a.first == b.first && a.second < b.second);
    };
    std::partial_sort(scored.begin(), scored.begin() + static_cast<std::ptrdiff_t>(k), scored.end(), better);

    results.reserve(k);
    for (size_t i = 0; i < k; ++i) {
        const auto& row = snapshot_.rows[scored[i].second];
        results.push_back(SearchResult{row.id, row.text, static_cast<double>(scored[i].first), row.metadata});
    }
    return results;
}

HealthStatus InMemoryStorage::health() {
    HealthStatus status;
    status.healthy = true;
    status.message = "OK";
    status.total_chunks = snapshot_.count();
    status.latency = std::chrono::milliseconds(0);
    return status;
}
