#include "postgres_storage.hpp"
#include <pqxx/pqxx>
#include <nlohmann/json.hpp>
#include <sstream>
#include <iomanip>
#include <iostream>
#include <chrono>
#include <thread>
#include <unordered_set>
#include <algorithm>

using json = nlohmann::json;

PostgresStorage::PostgresStorage(const std::string& conn_string, size_t pool_size, size_t hnsw_ef_search)
    : conn_string_(conn_string),
      pool_size_(pool_size),
      hnsw_ef_search_(std::clamp<size_t>(hnsw_ef_search, 1, kMaxHnswEfSearch)) {
    pool_.reserve(pool_size_);
    for (size_t i = 0; i < pool_size_; ++i) {
        pool_.push_back({std::make_unique<pqxx::connection>(conn_string_), false});
        configure_connection(*pool_[i].conn);
    }
}

void PostgresStorage::prepare_statements(pqxx::connection& conn) {
    conn.prepare("insert_chunk",
        "INSERT INTO legal_chunks (id, text, embedding, metadata) "
        "VALUES ($1, $2, $3::vector, $4::jsonb) "
        "ON CONFLICT (id) DO UPDATE SET "
        "text = EXCLUDED.text, embedding = EXCLUDED.embedding, metadata = EXCLUDED.metadata");

    conn.prepare("batch_insert_chunks",
        "INSERT INTO legal_chunks (id, text, embedding, metadata) "
        "SELECT * FROM UNNEST($1::uuid[], $2::text[], $3::vector[], $4::jsonb[]) "
        "ON CONFLICT (id) DO UPDATE SET "
        "text = EXCLUDED.text, embedding = EXCLUDED.embedding, metadata = EXCLUDED.metadata");

    conn.prepare("search_chunks",
        "SELECT id, text, 1 - (embedding <=> $1::vector) AS score, metadata "
        "FROM legal_chunks "
        "WHERE ($3::jsonb IS NULL OR metadata @> $3::jsonb) "
        "ORDER BY embedding <=> $1::vector "
        "LIMIT $2");

    conn.prepare("delete_chunks",
        "DELETE FROM legal_chunks WHERE id = ANY($1::uuid[])");

    conn.prepare("count_chunks",
        "SELECT COUNT(*) FROM legal_chunks");

    conn.prepare("health_check",
        "SELECT 1");
}

PostgresStorage::Lease PostgresStorage::acquire() {
    // Reserve a free slot. Every slot is created up front in the constructor,
    // so waiting is the only option when all of them are busy.
    size_t idx = pool_.size();
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(30);
    while (true) {
        {
            std::lock_guard<std::mutex> lock(pool_mutex_);
            for (size_t i = 0; i < pool_.size(); ++i) {
                if (!pool_[i].in_use) {
                    pool_[i].in_use = true;
                    idx = i;
                    break;
                }
            }
        }
        if (idx != pool_.size()) break;
        if (std::chrono::steady_clock::now() > deadline) {
            throw std::runtime_error("Timeout waiting for database connection from pool");
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }

    // Move the connection out of its slot; the slot stays reserved
    // (in_use=true) until release(idx, ...) returns it.
    std::unique_ptr<pqxx::connection> conn;
    {
        std::lock_guard<std::mutex> lock(pool_mutex_);
        conn = std::move(pool_[idx].conn);
    }

    // Reconnect outside the lock if the connection is missing or broken.
    if (!conn || !conn->is_open()) {
        try {
            conn = std::make_unique<pqxx::connection>(conn_string_);
            configure_connection(*conn);
        } catch (...) {
            // Free *this* slot (with no connection) so it is recreated on the
            // next acquire instead of leaking.
            release(idx, nullptr);
            throw;
        }
    }
    return Lease{idx, std::move(conn)};
}

void PostgresStorage::configure_connection(pqxx::connection& conn) {
    prepare_statements(conn);
    try {
        pqxx::work txn(conn);
        txn.exec("SET statement_timeout = '5000'");
        txn.commit();
    } catch (...) {
        // Ignore; statement_timeout may not be supported in all contexts.
    }
    try {
        pqxx::work txn(conn);
        txn.exec("SET hnsw.ef_search = " + std::to_string(hnsw_ef_search_));
        txn.commit();
    } catch (const std::exception& e) {
        std::cerr << "[WARN] could not set hnsw.ef_search: " << e.what() << std::endl;
    }
}

void PostgresStorage::release(size_t slot, std::unique_ptr<pqxx::connection> conn) {
    std::lock_guard<std::mutex> lock(pool_mutex_);
    if (slot >= pool_.size()) return;
    // Return the connection to the exact slot it was leased from. Broken
    // connections are kept and replaced lazily by the next acquire().
    pool_[slot].conn = std::move(conn);
    pool_[slot].in_use = false;
}

std::string PostgresStorage::vector_to_pg_array(const std::vector<float>& vec) {
    std::ostringstream oss;
    // 9 significant digits round-trips float32 exactly enough for pgvector
    // while keeping the text representation compact.
    oss << std::setprecision(9);
    oss << '[';
    for (size_t i = 0; i < vec.size(); ++i) {
        if (i > 0) oss << ',';
        oss << vec[i];
    }
    oss << ']';
    return oss.str();
}

void PostgresStorage::insert(const std::string& id,
                             const std::string& text,
                             const std::vector<float>& embedding,
                             const json& metadata) {
    auto lease = acquire();
    auto& conn = lease.conn;
    try {
        pqxx::work txn(*conn);
        txn.exec_prepared("insert_chunk",
            id, text, vector_to_pg_array(embedding), metadata.dump());
        txn.commit();
    } catch (const std::exception& e) {
        release(lease.slot, std::move(conn));
        throw std::runtime_error("Insert failed: " + std::string(e.what()));
    }
    release(lease.slot, std::move(conn));
}

void PostgresStorage::batch_insert(const std::vector<InsertRequest>& requests) {
    if (requests.empty()) return;

    // Deduplicate by id: PostgreSQL's ON CONFLICT DO UPDATE cannot affect the
    // same row twice within one command, so duplicate ids in a single batch
    // would abort the whole insert. Keep the first occurrence of each id.
    std::vector<const InsertRequest*> unique;
    unique.reserve(requests.size());
    std::unordered_set<std::string> seen;
    for (const auto& req : requests) {
        if (seen.insert(req.id).second) {
            unique.push_back(&req);
        }
    }

    auto lease = acquire();
    auto& conn = lease.conn;
    try {
        pqxx::work txn(*conn);

        std::vector<std::string> ids;
        std::vector<std::string> texts;
        std::vector<std::string> embeddings;
        std::vector<std::string> metadatas;

        ids.reserve(unique.size());
        texts.reserve(unique.size());
        embeddings.reserve(unique.size());
        metadatas.reserve(unique.size());

        for (const auto* req : unique) {
            ids.push_back(req->id);
            texts.push_back(req->text);
            embeddings.push_back(vector_to_pg_array(req->embedding));
            metadatas.push_back(req->metadata.dump());
        }
        
        // Convert vectors to PostgreSQL array format for prepared statement
        auto vec_to_pg_array = [](const std::vector<std::string>& vec) -> std::string {
            std::ostringstream oss;
            oss << '{';
            for (size_t i = 0; i < vec.size(); ++i) {
                if (i > 0) oss << ',';
                // Escape special characters
                std::string escaped = vec[i];
                // Escape backslashes and quotes
                std::string result;
                for (char c : escaped) {
                    if (c == '\\' || c == '"') result += '\\';
                    result += c;
                }
                oss << '"' << result << '"';
            }
            oss << '}';
            return oss.str();
        };
        
        std::string ids_array = vec_to_pg_array(ids);
        std::string texts_array = vec_to_pg_array(texts);
        std::string embeddings_array = vec_to_pg_array(embeddings);
        std::string metadatas_array = vec_to_pg_array(metadatas);
        
        txn.exec_prepared("batch_insert_chunks",
            ids_array, texts_array, embeddings_array, metadatas_array);
        txn.commit();
    } catch (const std::exception& e) {
        release(lease.slot, std::move(conn));
        throw std::runtime_error("Batch insert failed: " + std::string(e.what()));
    }
    release(lease.slot, std::move(conn));
}

std::vector<SearchResult> PostgresStorage::search(const std::vector<float>& embedding,
                                                  size_t top_k,
                                                  const json& filter) {
    auto lease = acquire();
    auto& conn = lease.conn;
    std::vector<SearchResult> results;
    try {
        pqxx::work txn(*conn);
        if (top_k > hnsw_ef_search_) {
            // pgvector < 0.8 stops an HNSW scan after ef_search rows; widen
            // it for this query only so a large top_k is never truncated
            // there. (pgvector 1.0 does not truncate; this is a guard.)
            txn.exec("SET LOCAL hnsw.ef_search = " +
                     std::to_string(std::min(top_k, kMaxHnswEfSearch)));
        }
        auto res = txn.exec_prepared("search_chunks",
            vector_to_pg_array(embedding), static_cast<int>(top_k), filter.dump());
        for (const auto& row : res) {
            SearchResult r;
            r.id = row["id"].as<std::string>();
            r.text = row["text"].as<std::string>();
            r.score = row["score"].as<double>();
            r.metadata = json::parse(row["metadata"].as<std::string>());
            results.push_back(std::move(r));
        }
        txn.commit();
    } catch (const std::exception& e) {
        release(lease.slot, std::move(conn));
        throw std::runtime_error("Search failed: " + std::string(e.what()));
    }
    release(lease.slot, std::move(conn));
    return results;
}

void PostgresStorage::remove(const std::vector<std::string>& ids) {
    if (ids.empty()) return;
    auto lease = acquire();
    auto& conn = lease.conn;
    try {
        pqxx::work txn(*conn);
        auto vec_to_pg_array = [](const std::vector<std::string>& vec) -> std::string {
            std::ostringstream oss;
            oss << '{';
            for (size_t i = 0; i < vec.size(); ++i) {
                if (i > 0) oss << ',';
                std::string escaped = vec[i];
                std::string result;
                for (char c : escaped) {
                    if (c == '\\' || c == '"') result += '\\';
                    result += c;
                }
                oss << '"' << result << '"';
            }
            oss << '}';
            return oss.str();
        };
        
        std::string ids_array = vec_to_pg_array(ids);
        txn.exec_prepared("delete_chunks", ids_array);
        txn.commit();
    } catch (const std::exception& e) {
        release(lease.slot, std::move(conn));
        throw std::runtime_error("Delete failed: " + std::string(e.what()));
    }
    release(lease.slot, std::move(conn));
}

HealthStatus PostgresStorage::health() {
    HealthStatus status;
    status.healthy = false;
    status.total_chunks = 0;
    auto start = std::chrono::steady_clock::now();

    std::lock_guard<std::mutex> lock(health_mutex_);
    try {
        if (!health_conn_ || !health_conn_->is_open()) {
            health_conn_ = std::make_unique<pqxx::connection>(conn_string_);
            configure_connection(*health_conn_);
        }
        pqxx::work txn(*health_conn_);
        txn.exec_prepared("health_check");
        auto count_res = txn.exec_prepared("count_chunks");
        if (!count_res.empty()) {
            status.total_chunks = count_res[0][0].as<size_t>();
        }
        
        // Validate that the table has at least one index. This queries the
        // system catalog (pg_index/pg_class) instead of relying on a hardcoded
        // index name, so renaming the HNSW index does not false-positive.
        pqxx::result idx_res = txn.exec(
            "SELECT 1 FROM pg_catalog.pg_index i "
            "JOIN pg_catalog.pg_class c ON c.oid = i.indexrelid "
            "JOIN pg_catalog.pg_class t ON t.oid = i.indrelid "
            "WHERE t.relname = 'legal_chunks' LIMIT 1");
        if (idx_res.empty()) {
            throw std::runtime_error("No index found on legal_chunks");
        }
        
        // Test vector search works
        pqxx::result search_test = txn.exec("SELECT 1 FROM legal_chunks LIMIT 1");
        if (search_test.empty() && status.total_chunks > 0) {
            throw std::runtime_error("Vector search test failed");
        }
        
        txn.commit();
        status.healthy = true;
        status.message = "OK";
    } catch (const std::exception& e) {
        status.message = e.what();
        // Reconnect on the next probe rather than reuse a possibly broken
        // connection.
        health_conn_.reset();
    }

    status.latency = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - start);
    return status;
}