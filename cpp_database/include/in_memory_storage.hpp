#ifndef IN_MEMORY_STORAGE_HPP
#define IN_MEMORY_STORAGE_HPP

#include "snapshot.hpp"
#include "storage.hpp"

// Read-only StorageRepository backed by a shard snapshot held in memory.
//
// Used by the serverless shard Lambdas: the shard downloads its snapshot on
// cold start and answers searches with a brute-force cosine scan. For the
// legal corpus (~10k chunks x 384 dims per shard at most) a full scan costs
// well under a millisecond, so no ANN index is needed.
//
// Vectors are L2-normalised at load time and queries are normalised per call,
// so the dot product equals cosine similarity -- the same score pgvector
// returns as `1 - (embedding <=> query)` in the Postgres backend.
class InMemoryStorage : public StorageRepository {
public:
    explicit InMemoryStorage(Snapshot snapshot);

    void insert(const std::string& id,
                const std::string& text,
                const std::vector<float>& embedding,
                const json& metadata) override;

    void batch_insert(const std::vector<InsertRequest>& requests) override;

    std::vector<SearchResult> search(const std::vector<float>& embedding,
                                     size_t top_k,
                                     const json& filter = json::object()) override;

    void remove(const std::vector<std::string>& ids) override;

    HealthStatus health() override;

    size_t size() const { return snapshot_.count(); }
    uint32_t dim() const { return snapshot_.dim; }

private:
    Snapshot snapshot_;
};

// JSONB-style containment (`metadata @> filter`) for the subset of semantics
// the gateway uses: every key in `filter` must be present in `metadata` with
// an equal value; nested objects are matched recursively; an array filter
// matches when every element is contained in the metadata array.
bool json_contains(const json& metadata, const json& filter);

#endif
