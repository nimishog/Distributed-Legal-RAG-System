#ifndef POSTGRES_STORAGE_HPP
#define POSTGRES_STORAGE_HPP

#include "storage.hpp"
#include <pqxx/pqxx>
#include <string>
#include <memory>
#include <mutex>
#include <vector>

class PostgresStorage : public StorageRepository {
public:
    // hnsw_ef_search: candidate-list size for pgvector's HNSW index (pgvector
    // default 40). A larger list brings the approximate search closer to the
    // exact result that the Lambda shards compute.
    static constexpr size_t kDefaultHnswEfSearch = 200;
    static constexpr size_t kMaxHnswEfSearch = 1000;  // pgvector's upper bound

    explicit PostgresStorage(const std::string& conn_string, size_t pool_size = 4,
                             size_t hnsw_ef_search = kDefaultHnswEfSearch);
    ~PostgresStorage() override = default;

    void insert(const std::string& id,
                const std::string& text,
                const std::vector<float>& embedding,
                const nlohmann::json& metadata) override;

    void batch_insert(const std::vector<InsertRequest>& requests) override;

    std::vector<SearchResult> search(const std::vector<float>& embedding,
                                     size_t top_k,
                                     const nlohmann::json& filter = nlohmann::json::object()) override;

    void remove(const std::vector<std::string>& ids) override;

    HealthStatus health() override;

private:
    struct ConnectionWrapper {
        std::unique_ptr<pqxx::connection> conn;
        bool in_use = false;
    };

    struct Lease {
        size_t slot;
        std::unique_ptr<pqxx::connection> conn;
    };

    Lease acquire();
    void release(size_t slot, std::unique_ptr<pqxx::connection> conn);
    void configure_connection(pqxx::connection& conn);

    std::string conn_string_;
    size_t pool_size_;
    size_t hnsw_ef_search_;

    // health() uses its own connection, not the query pool: when every pooled
    // connection is busy serving searches, a health probe would otherwise wait
    // behind them, time out at the router, and get a busy-but-working shard
    // marked down.
    std::unique_ptr<pqxx::connection> health_conn_;
    std::mutex health_mutex_;
    std::vector<ConnectionWrapper> pool_;
    std::mutex pool_mutex_;

    void prepare_statements(pqxx::connection& conn);
    static std::string vector_to_pg_array(const std::vector<float>& vec);
};

#endif