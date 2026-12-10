#include "router.hpp"
#include "merge.hpp"
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <netdb.h>
#include <unistd.h>
#include <cstring>
#include <iostream>
#include <thread>
#include <chrono>
#include <future>
#include <optional>
#include <map>
#include <vector>
#include <string>
#include <algorithm>
#include <nlohmann/json.hpp>
#include <cctype>

using json = nlohmann::json;

// Logging levels
enum class LogLevel { DEBUG = 0, INFO = 1, WARN = 2, ERROR = 3 };

// Global log level (can be set via environment variable)
static LogLevel g_log_level = []() {
    const char* env = std::getenv("LOG_LEVEL");
    if (env) {
        std::string level = env;
        if (level == "DEBUG") return LogLevel::DEBUG;
        if (level == "INFO") return LogLevel::INFO;
        if (level == "WARN") return LogLevel::WARN;
        if (level == "ERROR") return LogLevel::ERROR;
    }
    return LogLevel::INFO;
}();

#define LOG_DEBUG(msg) do { if (g_log_level <= LogLevel::DEBUG) std::cerr << "[DEBUG] " << msg << std::endl; } while(0)
#define LOG_INFO(msg) do { if (g_log_level <= LogLevel::INFO) std::cerr << "[INFO] " << msg << std::endl; } while(0)
#define LOG_WARN(msg) do { if (g_log_level <= LogLevel::WARN) std::cerr << "[WARN] " << msg << std::endl; } while(0)
#define LOG_ERROR(msg) do { if (g_log_level <= LogLevel::ERROR) std::cerr << "[ERROR] " << msg << std::endl; } while(0)

// Constants
constexpr size_t MAX_FRAME_SIZE = 16 * 1024 * 1024;  // 16 MB
constexpr size_t MAX_HTTP_HEADER_SIZE = 16 * 1024;   // 16 KB
constexpr size_t DEFAULT_POOL_SIZE = 8;
constexpr size_t REPLICATION_FACTOR = 2;

namespace {

// Read exactly n bytes. Returns false on EOF/error/partial read.
bool read_all(int fd, void* buffer, size_t n) {
    char* ptr = static_cast<char*>(buffer);
    size_t total = 0;
    while (total < n) {
        ssize_t r = ::read(fd, ptr + total, n - total);
        if (r <= 0) return false;
        total += static_cast<size_t>(r);
    }
    return true;
}

// Write exactly n bytes. Returns false on error/partial write.
bool write_all(int fd, const void* buffer, size_t n) {
    const char* ptr = static_cast<const char*>(buffer);
    size_t total = 0;
    while (total < n) {
        ssize_t r = ::write(fd, ptr + total, n - total);
        if (r <= 0) return false;
        total += static_cast<size_t>(r);
    }
    return true;
}

// Validate the canonical 8-4-4-4-12 UUID form. The `legal_chunks.id` column
// is a PostgreSQL UUID, so malformed ids are rejected early with INVALID_ARG
// instead of surfacing as an opaque INTERNAL error.
bool is_valid_uuid(const std::string& id) {
    if (id.size() != 36) return false;
    for (size_t i = 0; i < id.size(); ++i) {
        char c = id[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (c != '-') return false;
        } else if (!std::isxdigit(static_cast<unsigned char>(c))) {
            return false;
        }
    }
    return true;
}

size_t env_pool_size_per_node() {
    const char* pool_size_env = std::getenv("ROUTER_POOL_SIZE");
    const size_t size = pool_size_env ? std::stoul(pool_size_env) : DEFAULT_POOL_SIZE;
    return std::max<size_t>(size, 1);
}

}  // namespace

Router::Router(int port, const std::vector<Node>& nodes, int http_port, size_t worker_threads, size_t max_request_queue)
    : port_(port), http_port_(http_port > 0 ? http_port : port + 1), server_fd_(-1), http_server_fd_(-1), running_(false),
      pool_size_per_node_(env_pool_size_per_node()),
      // One thread per upstream connection. The queue absorbs bursts: every
      // client handler waits on its own tasks, so a queued task only waits
      // for a connection it would otherwise have waited for anyway.
      upstream_pool_(pool_size_per_node_ * std::max<size_t>(nodes.size(), 1),
                     std::max<size_t>(max_request_queue, 1) * std::max<size_t>(nodes.size(), 1) * REPLICATION_FACTOR),
      worker_pool_(worker_threads, max_request_queue) {
    const char* idle_env = std::getenv("ROUTER_CLIENT_IDLE_TIMEOUT");
    if (idle_env) client_idle_timeout_ = std::chrono::seconds(std::stol(idle_env));
    for (const auto& node : nodes) {
        hash_ring_.add_node(node.id, node.host, node.port);
    }
}

Router::~Router() {
    stop();
}

ThreadPool::ThreadPool(size_t num_threads, size_t max_queue_size)
    : max_queue_size_(max_queue_size), stop_(false) {
    for (size_t i = 0; i < num_threads; ++i) {
        workers_.emplace_back([this]() {
            while (true) {
                std::function<void()> task;
                {
                    std::unique_lock<std::mutex> lock(queue_mutex_);
                    condition_.wait(lock, [this]() { return stop_ || !queue_.empty(); });
                    if (stop_ && queue_.empty()) return;
                    task = std::move(queue_.front());
                    queue_.pop();
                }
                task();
            }
        });
    }
}

ThreadPool::~ThreadPool() {
    {
        std::unique_lock<std::mutex> lock(queue_mutex_);
        stop_ = true;
        condition_.notify_all();
    }
    for (std::thread& worker : workers_) {
        if (worker.joinable()) worker.join();
    }
}

void Router::start() {
    // Main binary protocol server
    server_fd_ = ::socket(AF_INET, SOCK_STREAM, 0);
    if (server_fd_ == -1) {
        throw std::runtime_error("Failed to create socket");
    }

    int opt = 1;
    setsockopt(server_fd_.load(), SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = INADDR_ANY;
    addr.sin_port = htons(port_);

    if (::bind(server_fd_.load(), (sockaddr*)&addr, sizeof(addr)) < 0) {
        throw std::runtime_error("Failed to bind");
    }

    if (::listen(server_fd_.load(), 1024) < 0) {
        throw std::runtime_error("Failed to listen");
    }

    // HTTP health check server
    http_server_fd_ = ::socket(AF_INET, SOCK_STREAM, 0);
    if (http_server_fd_ == -1) {
        throw std::runtime_error("Failed to create HTTP socket");
    }

    setsockopt(http_server_fd_.load(), SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

    sockaddr_in http_addr{};
    http_addr.sin_family = AF_INET;
    http_addr.sin_addr.s_addr = INADDR_ANY;
    http_addr.sin_port = htons(http_port_);

    if (::bind(http_server_fd_.load(), (sockaddr*)&http_addr, sizeof(http_addr)) < 0) {
        throw std::runtime_error("Failed to bind HTTP port");
    }

    if (::listen(http_server_fd_.load(), 128) < 0) {
        throw std::runtime_error("Failed to listen on HTTP port");
    }

    running_ = true;
    health_thread_ = std::thread(&Router::health_check_loop, this);
    http_thread_ = std::thread(&Router::run_http_accept_loop, this);
    std::cout << "Router listening on port " << port_ << " (binary), " << http_port_ << " (HTTP)" << std::endl;
    run_accept_loop();
}

void Router::request_stop() {
    // Async-signal-safe: an atomic store plus shutdown(2). shutdown() wakes
    // the blocked accept() calls so both accept loops return; the rest of the
    // teardown happens in stop() on a normal thread.
    running_ = false;
    const int fd = server_fd_;
    if (fd != -1) ::shutdown(fd, SHUT_RDWR);
    const int http_fd = http_server_fd_;
    if (http_fd != -1) ::shutdown(http_fd, SHUT_RDWR);
}

void Router::stop() {
    request_stop();
    {
        std::lock_guard<std::mutex> lock(stop_mutex_);
        stop_cv_.notify_all();
    }
    const int fd = server_fd_.exchange(-1);
    if (fd != -1) ::close(fd);
    const int http_fd = http_server_fd_.exchange(-1);
    if (http_fd != -1) ::close(http_fd);

    // Wait for in-flight requests to complete (with timeout)
    auto deadline = std::chrono::steady_clock::now() + shutdown_timeout_;
    while (in_flight_requests_.load() > 0) {
        if (std::chrono::steady_clock::now() > deadline) {
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }

    if (health_thread_.joinable()) {
        health_thread_.join();
    }
    if (http_thread_.joinable()) {
        http_thread_.join();
    }
    std::lock_guard<std::mutex> lock(pool_mutex_);
    for (auto& [node_id, pool] : connection_pools_) {
        for (auto& conn : pool) {
            if (conn->fd != -1) close(conn->fd);
        }
    }
}

void Router::health_check_loop() {
    while (running_) {
        {
            std::unique_lock<std::mutex> lock(stop_mutex_);
            stop_cv_.wait_for(lock, health_interval_, [this]() { return !running_.load(); });
        }
        if (!running_) break;

        auto nodes = hash_ring_.get_all_nodes();
        for (const auto& node : nodes) {
            auto endpoint = resolve_hostname(node.host);
            if (!endpoint.has_value()) {
                hash_ring_.mark_healthy(node.id, false);
                continue;
            }
            endpoint->port = node.port;

            int fd = socket(AF_INET, SOCK_STREAM, 0);
            if (fd < 0) {
                hash_ring_.mark_healthy(node.id, false);
                continue;
            }

            sockaddr_in addr = create_sockaddr(endpoint.value());

            struct timeval tv{2, 0};
            setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
            setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

            bool healthy = connect(fd, (sockaddr*)&addr, sizeof(addr)) == 0;
            if (healthy) {
                std::string req = R"({"op":"health"})";
                uint32_t len = htonl(static_cast<uint32_t>(req.size()));
                if (write_all(fd, &len, sizeof(len)) && write_all(fd, req.data(), req.size())) {
                    uint32_t resp_len = 0;
                    if (read_all(fd, &resp_len, sizeof(resp_len))) {
                        resp_len = ntohl(resp_len);
                        if (resp_len > MAX_FRAME_SIZE) {
                            healthy = false;
                        } else {
                            std::string resp(resp_len, '\0');
                            if (read_all(fd, &resp[0], resp_len)) {
                                try {
                                    json j = json::parse(resp);
                                    healthy = j.value("healthy", false);
                                } catch (...) {
                                    healthy = false;
                                }
                            } else {
                                healthy = false;
                            }
                        }
                    } else {
                        healthy = false;
                    }
                } else {
                    healthy = false;
                }
            }
            close(fd);
            hash_ring_.mark_healthy(node.id, healthy);
        }
    }
}

void Router::run_http_accept_loop() {
    while (running_) {
        sockaddr_in client_addr{};
        socklen_t client_len = sizeof(client_addr);
        int client_fd = ::accept(http_server_fd_.load(), (sockaddr*)&client_addr, &client_len);
        if (client_fd < 0) {
            if (!running_) break;
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
            LOG_WARN("HTTP accept error: " << std::strerror(errno));
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
            continue;
        }
        // Bound how long a slow client can block the (single-threaded)
        // health endpoint, which the container healthcheck depends on.
        struct timeval http_tv{2, 0};
        setsockopt(client_fd, SOL_SOCKET, SO_RCVTIMEO, &http_tv, sizeof(http_tv));
        setsockopt(client_fd, SOL_SOCKET, SO_SNDTIMEO, &http_tv, sizeof(http_tv));
        handle_http_client(client_fd);
    }
}

void Router::handle_http_client(int client_fd) {
    std::string request;
    if (!read_http_request(client_fd, request)) {
        close(client_fd);
        return;
    }

    bool is_health = request.rfind("GET /health", 0) == 0 ||
                     request.rfind("GET /healthz", 0) == 0 ||
                     request.rfind("GET /ready", 0) == 0 ||
                     request.rfind("GET /live", 0) == 0;

    if (is_health) {
        auto nodes = hash_ring_.get_all_nodes();
        bool has_healthy = false;
        for (const auto& node : nodes) {
            if (node.healthy) {
                has_healthy = true;
                break;
            }
        }
        std::string body = has_healthy
            ? "{\"status\":\"ok\",\"healthy\":true,\"service\":\"router\"}"
            : "{\"status\":\"degraded\",\"healthy\":false,\"service\":\"router\",\"reason\":\"no healthy database nodes\"}";
        std::string response = "HTTP/1.1 " + std::string(has_healthy ? "200 OK" : "503 Service Unavailable") + "\r\n"
                               "Content-Type: application/json\r\n"
                               "Content-Length: " + std::to_string(body.size()) + "\r\n\r\n" + body;
        write_all(client_fd, response.c_str(), response.size());
    } else {
        std::string body = "{\"status\":\"error\",\"code\":\"NOT_FOUND\",\"message\":\"Not found\"}";
        std::string response = "HTTP/1.1 404 Not Found\r\n"
                               "Content-Type: application/json\r\n"
                               "Content-Length: " + std::to_string(body.size()) + "\r\n\r\n" + body;
        write_all(client_fd, response.c_str(), response.size());
    }
    close(client_fd);
}

void Router::run_accept_loop() {
    while (running_) {
        sockaddr_in client_addr{};
        socklen_t client_len = sizeof(client_addr);
        int client_fd = ::accept(server_fd_.load(), (sockaddr*)&client_addr, &client_len);
        if (client_fd < 0) {
            if (!running_) break;
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK || errno == ECONNABORTED) continue;
            LOG_WARN("Accept error: " << std::strerror(errno));
            // EMFILE/ENFILE/ENOMEM under load: back off instead of spinning.
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            continue;
        }

        if (!worker_pool_.enqueue([this, client_fd]() {
            handle_client(client_fd);
        })) {
            std::string err = R"({"status":"error","code":"TOO_MANY_REQUESTS","message":"Server busy"})";
            write_frame(client_fd, err);
            close(client_fd);
        }
    }
}

bool Router::send_to_node(const Node& node, const std::string& request, std::string& response) {
    // A pooled connection may have been closed by the shard while idle (the
    // shard drops idle clients after 30 s). Such a failure is detected only
    // on use, so retry exactly once on a freshly connected socket. Only
    // reused connections are retried: a failure on a fresh connection means
    // the node itself is unhealthy and retrying would just double the wait.
    for (int attempt = 0; attempt < 2; ++attempt) {
        auto conn = acquire_connection(node);
        if (!conn) {
            return false;
        }
        const bool was_reused = conn->reused;
        bool ok = false;
        response.clear();
        if (write_frame(conn->fd, request)) {
            ok = read_frame(conn->fd, response);
        }

        if (ok) {
            release_connection(conn);
            return true;
        }

        // Invalidate the connection so the pool recreates it on the next
        // acquire instead of reusing a broken fd.
        {
            std::lock_guard<std::mutex> lock(pool_mutex_);
            conn->valid = false;
            if (conn->fd != -1) {
                close(conn->fd);
                conn->fd = -1;
            }
            conn->in_use = false;
            conn->last_used = std::chrono::steady_clock::now();
        }
        if (!was_reused) break;
    }
    response.clear();
    return false;
}

UpstreamConnection* Router::acquire_connection(const Node& node) {
    UpstreamConnection* conn = nullptr;
    auto wait_deadline = std::chrono::steady_clock::now() + std::chrono::seconds(2);
    while (true) {
        {
            std::lock_guard<std::mutex> lock(pool_mutex_);
            auto& pool = connection_pools_[node.id];
            auto now = std::chrono::steady_clock::now();

            // Clean up idle/invalid connections first. Close the socket before
            // dropping the slot: UpstreamConnection does not own its fd, so
            // erasing alone would leak it (half-closed once the shard's own
            // idle timeout fires).
            auto it = pool.begin();
            while (it != pool.end()) {
                if (!(*it)->in_use &&
                    (now - (*it)->last_used > idle_timeout_ || !(*it)->valid || (*it)->fd == -1)) {
                    if ((*it)->fd != -1) {
                        ::close((*it)->fd);
                        (*it)->fd = -1;
                    }
                    it = pool.erase(it);
                } else {
                    ++it;
                }
            }

            // Prefer an already-connected, free connection.
            for (auto& c : pool) {
                if (!c->in_use && c->valid && c->fd != -1) {
                    c->in_use = true;
                    c->last_used = now;
                    conn = c.get();
                    break;
                }
            }

            // Otherwise take any free slot.
            if (!conn) {
                for (auto& c : pool) {
                    if (!c->in_use) {
                        c->in_use = true;
                        c->last_used = now;
                        conn = c.get();
                        break;
                    }
                }
            }

            // Create a new connection if under the per-node limit.
            if (!conn && pool.size() < pool_size_per_node_) {
                pool.push_back(std::make_unique<UpstreamConnection>());
                conn = pool.back().get();
                conn->node_id = node.id;
                conn->in_use = true;
                conn->last_used = now;
            }
        }

        if (conn) break;

        if (std::chrono::steady_clock::now() >= wait_deadline) {
            return nullptr;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }

    conn->reused = (conn->fd != -1 && conn->valid);

    // Connect outside the pool lock so DNS/connect latency does not stall
    // every other request.
    if (conn->fd == -1 || !conn->valid) {
        if (!ensure_connected(conn, node)) {
            // Retry once on a fresh connection: remove stale slot and create new if possible.
            {
                std::lock_guard<std::mutex> lock(pool_mutex_);
                // mark current invalid
                conn->valid = false;
                if (conn->fd != -1) { close(conn->fd); conn->fd = -1; }
                conn->in_use = false;
            }
            // try create new
            UpstreamConnection* newconn = nullptr;
            {
                std::lock_guard<std::mutex> lock(pool_mutex_);
                auto& pool = connection_pools_[node.id];
                if (pool.size() < pool_size_per_node_) {
                    pool.push_back(std::make_unique<UpstreamConnection>());
                    newconn = pool.back().get();
                    newconn->node_id = node.id;
                    newconn->in_use = true;
                    newconn->last_used = std::chrono::steady_clock::now();
                }
            }
            if (!newconn) {
                return nullptr;
            }
            conn = newconn;
            if (conn->fd == -1 || !conn->valid) {
                if (!ensure_connected(conn, node)) {
                    std::lock_guard<std::mutex> lock(pool_mutex_);
                    conn->in_use = false;
                    conn->valid = false;
                    return nullptr;
                }
            }
        }
    }
    return conn;
}

void Router::release_connection(UpstreamConnection* conn) {
    if (conn) {
        std::lock_guard<std::mutex> lock(pool_mutex_);
        conn->in_use = false;
        conn->last_used = std::chrono::steady_clock::now();
    }
}

bool Router::ensure_connected(UpstreamConnection* conn, const Node& node) {
    if (conn->fd != -1 && conn->valid) {
        return true;
    }

    if (conn->fd != -1) {
        close(conn->fd);
        conn->fd = -1;
    }

    conn->fd = socket(AF_INET, SOCK_STREAM, 0);
    if (conn->fd < 0) {
        conn->valid = false;
        return false;
    }

    int opt = 1;
    setsockopt(conn->fd, SOL_SOCKET, SO_KEEPALIVE, &opt, sizeof(opt));

    auto endpoint = resolve_hostname(node.host);
    if (!endpoint.has_value()) {
        close(conn->fd);
        conn->fd = -1;
        conn->valid = false;
        return false;
    }
    endpoint->port = node.port;

    sockaddr_in addr = create_sockaddr(endpoint.value());

    struct timeval tv{5, 0};
    setsockopt(conn->fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(conn->fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    if (connect(conn->fd, (sockaddr*)&addr, sizeof(addr)) < 0) {
        close(conn->fd);
        conn->fd = -1;
        conn->valid = false;
        return false;
    }

    conn->valid = true;
    return true;
}

bool Router::read_frame(int fd, std::string& payload) {
    uint32_t len = 0;
    if (!read_all(fd, &len, sizeof(len))) return false;

    len = ntohl(len);
    if (len > MAX_FRAME_SIZE) return false;

    payload.resize(len);
    if (len > 0 && !read_all(fd, &payload[0], len)) return false;
    return true;
}

bool Router::read_http_request(int fd, std::string& out_request) {
    std::string request;
    char buf[1024];
    while (request.find("\r\n\r\n") == std::string::npos) {
        ssize_t n = recv(fd, buf, sizeof(buf), 0);
        if (n <= 0) return false;
        request.append(buf, static_cast<size_t>(n));
        if (request.size() > MAX_HTTP_HEADER_SIZE) return false;
    }
    out_request = request;
    return true;
}

std::optional<ResolvedEndpoint> Router::resolve_hostname(const std::string& hostname) {
    std::lock_guard<std::mutex> lock(dns_mutex_);
    auto now = std::chrono::steady_clock::now();

    auto it = dns_cache_.find(hostname);
    if (it != dns_cache_.end() && (now - it->second.resolved_at) < dns_ttl_) {
        return it->second;
    }

    struct addrinfo hints{}, *res;
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_flags = AI_ADDRCONFIG;

    int result = getaddrinfo(hostname.c_str(), nullptr, &hints, &res);
    if (result != 0 || !res) {
        if (it != dns_cache_.end()) {
            return it->second;
        }
        return std::nullopt;
    }

    char ip[INET_ADDRSTRLEN];
    const struct sockaddr_in* addr = reinterpret_cast<const struct sockaddr_in*>(res->ai_addr);
    inet_ntop(AF_INET, &addr->sin_addr, ip, INET_ADDRSTRLEN);
    freeaddrinfo(res);

    ResolvedEndpoint endpoint{ip, 0, now};
    dns_cache_[hostname] = endpoint;
    return endpoint;
}

struct sockaddr_in Router::create_sockaddr(const ResolvedEndpoint& endpoint) {
    struct sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(static_cast<uint16_t>(endpoint.port));
    inet_pton(AF_INET, endpoint.ip.c_str(), &addr.sin_addr);
    return addr;
}

bool Router::write_frame(int fd, const std::string& payload) {
    uint32_t len = htonl(static_cast<uint32_t>(payload.size()));
    if (!write_all(fd, &len, sizeof(len))) return false;
    if (!payload.empty() && !write_all(fd, payload.data(), payload.size())) return false;
    return true;
}

namespace {

// RAII guard so the in-flight counter is always decremented, even on early
// returns or exceptions.
struct InFlightGuard {
    std::atomic<int>& counter;
    explicit InFlightGuard(std::atomic<int>& c) : counter(c) { counter.fetch_add(1); }
    ~InFlightGuard() { counter.fetch_sub(1); }
};

std::vector<Node> healthy_nodes(const std::vector<Node>& nodes) {
    std::vector<Node> result;
    for (const auto& n : nodes) {
        if (n.healthy) result.push_back(n);
    }
    return result;
}

}  // namespace

void Router::handle_client(int client_fd) {
    InFlightGuard guard(in_flight_requests_);

    // Release this worker thread when a (pooled) client connection sits idle.
    // Each connection occupies one worker thread for its whole lifetime, so
    // without this, idle keep-alive connections from the gateway starve new
    // connections (including health checks) once they outnumber the workers.
    struct timeval idle_tv{static_cast<time_t>(client_idle_timeout_.count()), 0};
    setsockopt(client_fd, SOL_SOCKET, SO_RCVTIMEO, &idle_tv, sizeof(idle_tv));

    while (running_) {
        std::string request;
        if (!read_frame(client_fd, request)) {
            break;
        }
        if (request.empty()) {
            break;
        }

        json req;
        try {
            req = json::parse(request);
        } catch (...) {
            write_frame(client_fd, R"({"status":"error","code":"INVALID_ARG","message":"Invalid JSON"})");
            continue;
        }

        std::string op = req.value("op", "");

        std::string response;
        bool handled = false;

        try {
            if (op == "health") {
                handle_health(response);
                write_frame(client_fd, response);
                shutdown(client_fd, SHUT_WR);
                handled = true;
            } else if (op == "search") {
                handled = handle_search(req, request, response);
            } else if (op == "insert" || op == "batch_insert") {
                handled = handle_write(req, request, response);
            } else if (op == "delete") {
                handled = handle_delete(request, response);
            } else {
                response = R"({"status":"error","code":"INVALID_ARG","message":"Unknown operation"})";
                handled = true;
            }
        } catch (const std::exception& e) {
            response = R"({"status":"error","code":"UPSTREAM_FAILED","message":"Internal error"})";
            handled = true;
            LOG_ERROR("handle_client exception: " << e.what());
        }

        if (!handled) {
            continue;
        }

        if (op == "health") {
            break;
        }

        // No response replay cache: inserts are idempotent upserts and deletes
        // are idempotent, so a retried request is safe to execute again. A
        // replay cache keyed on the request body would instead return a stale
        // "ok" for insert -> delete -> insert (the second insert never runs).

        // Upstream calls are bounded by per-socket timeouts in
        // ensure_connected(), so the real outcome is always reported. (A
        // post-hoc "deadline exceeded" rewrite would tell the client a write
        // failed after it had already been committed.)

        if (!write_frame(client_fd, response)) {
            break;
        }
    }
    close(client_fd);
}

std::vector<bool> Router::run_parallel(const std::vector<std::function<bool()>>& tasks) {
    std::vector<std::future<bool>> futures;
    futures.reserve(tasks.size());
    for (const auto& task : tasks) {
        auto promise = std::make_shared<std::promise<bool>>();
        futures.push_back(promise->get_future());
        const bool queued = upstream_pool_.enqueue([promise, &task]() {
            bool ok = false;
            try { ok = task(); } catch (...) { ok = false; }
            promise->set_value(ok);
        });
        if (!queued) {
            LOG_WARN("Upstream pool queue full; treating shard call as failed");
            promise->set_value(false);
        }
    }
    // Wait for every task, even after a failure: they reference the
    // caller's stack (tasks, request and response buffers).
    std::vector<bool> results(tasks.size(), false);
    for (size_t i = 0; i < futures.size(); ++i) {
        results[i] = futures[i].get();
    }
    return results;
}

bool Router::handle_health(std::string& response) {
    // Report the shards as the background health checks last saw them, so a
    // client probing the binary port (the API gateway's /health) sees the
    // router as unhealthy when it cannot serve searches. Same fields as the
    // router Lambda's health response.
    const auto nodes = hash_ring_.get_all_nodes();
    json shards = json::array();
    size_t healthy = 0;
    for (const auto& node : nodes) {
        healthy += node.healthy ? 1 : 0;
        shards.push_back({{"id", node.id}, {"healthy", node.healthy}});
    }
    const bool ok = healthy > 0;
    response = json{{"status", ok ? "ok" : "error"},
                    {"healthy", ok},
                    {"partial", healthy < nodes.size()},
                    {"service", "router"},
                    {"shards", shards}}
                   .dump();
    return true;
}

bool Router::handle_search(const json& req, const std::string& raw_request, std::string& response) {
    size_t top_k = req.value("top_k", 10);

    auto nodes = healthy_nodes(hash_ring_.get_all_nodes());
    if (nodes.empty()) {
        response = R"({"status":"error","code":"UPSTREAM_FAILED","message":"No healthy database nodes"})";
        return true;
    }

    std::vector<std::string> raw_responses(nodes.size());
    std::vector<std::function<bool()>> tasks;
    tasks.reserve(nodes.size());
    for (size_t i = 0; i < nodes.size(); ++i) {
        tasks.push_back([this, &nodes, &raw_request, &raw_responses, i]() {
            return send_to_node(nodes[i], raw_request, raw_responses[i]);
        });
    }
    const auto ok = run_parallel(tasks);
    for (size_t i = 0; i < ok.size(); ++i) {
        if (!ok[i]) raw_responses[i].clear();
    }

    // Unhealthy nodes were not queried but still hold part of the corpus, so
    // they count as failed: expected = every node on the ring.
    response = merge_search_results(raw_responses, top_k, hash_ring_.get_all_nodes().size(),
                                    REPLICATION_FACTOR);
    return true;
}

bool Router::handle_write(const json& req, const std::string& raw_request, std::string& response) {
    const bool single = req.value("op", "") == "insert";

    // Group the payload by replica set: each chunk is placed by consistent
    // hashing on its *own* id (primary + replica), so one batch may fan out
    // to every shard. Each group is sent as its own batch.
    struct Group {
        std::vector<Node> targets;
        json chunks = json::array();
    };
    std::map<std::string, Group> groups;

    auto add_to_group = [&](const std::string& id, const json* chunk) -> bool {
        auto targets = hash_ring_.get_nodes(id, static_cast<int>(REPLICATION_FACTOR));
        if (targets.empty()) return false;
        std::string group_key;
        for (const auto& t : targets) group_key += t.id + ",";
        auto& group = groups[group_key];
        group.targets = std::move(targets);
        if (chunk) group.chunks.push_back(*chunk);
        return true;
    };

    if (single) {
        const std::string id = req.value("id", "");
        if (!is_valid_uuid(id)) {
            response = R"({"status":"error","code":"INVALID_ARG","message":"id must be a valid UUID"})";
            return true;
        }
        if (!add_to_group(id, nullptr)) {
            response = R"({"status":"error","code":"UPSTREAM_FAILED","message":"No healthy nodes"})";
            return true;
        }
    } else {
        const auto chunks = req.value("chunks", json::array());
        if (chunks.empty()) {
            response = R"({"status":"ok","partial":false})";
            return true;
        }
        for (const auto& chunk : chunks) {
            const std::string id = chunk.value("id", "");
            if (!is_valid_uuid(id)) {
                response = R"({"status":"error","code":"INVALID_ARG","message":"every chunk id must be a valid UUID"})";
                return true;
            }
            if (!add_to_group(id, &chunk)) {
                response = R"({"status":"error","code":"UPSTREAM_FAILED","message":"No healthy nodes"})";
                return true;
            }
        }
    }

    // Build one (request, target) job per group member and run them all
    // concurrently so total latency is that of the slowest shard.
    struct Job {
        const Group* group;
        size_t target_index;
        std::string request;
        std::string response;
    };
    std::vector<Job> jobs;
    for (const auto& [key, group] : groups) {
        const std::string payload = single
            ? raw_request
            : json{{"op", "batch_insert"}, {"chunks", group.chunks}}.dump();
        for (size_t i = 0; i < group.targets.size(); ++i) {
            jobs.push_back(Job{&group, i, payload, {}});
        }
    }

    std::vector<std::function<bool()>> tasks;
    tasks.reserve(jobs.size());
    for (auto& job : jobs) {
        tasks.push_back([this, &job]() {
            return send_to_node(job.group->targets[job.target_index], job.request, job.response);
        });
    }
    const auto sent = run_parallel(tasks);

    // Count, per group, how many replicas acknowledged with status "ok".
    std::map<const Group*, size_t> acked;
    for (size_t i = 0; i < jobs.size(); ++i) {
        if (!sent[i]) continue;
        try {
            if (json::parse(jobs[i].response).value("status", "") == "ok") {
                acked[jobs[i].group]++;
            }
        } catch (...) {
            // Unparseable response: treat as failure.
        }
    }

    // Every chunk must be stored on at least one shard. The write is
    // "partial" if any chunk has fewer than REPLICATION_FACTOR copies
    // (including when too few nodes are healthy to place both replicas).
    const size_t total_nodes = hash_ring_.get_all_nodes().size();
    const size_t wanted = std::min(REPLICATION_FACTOR, total_nodes);
    bool partial = false;
    for (const auto& [key, group] : groups) {
        const size_t ok_count = acked[&group];
        if (ok_count == 0) {
            response = R"({"status":"error","code":"UPSTREAM_FAILED","message":"All replicas failed for some chunks"})";
            return true;
        }
        if (ok_count < wanted) partial = true;
    }

    json resp;
    resp["status"] = "ok";
    resp["partial"] = partial;
    response = resp.dump();
    return true;
}

bool Router::handle_delete(const std::string& raw_request, std::string& response) {
    // Fail closed: a delete must reach every shard on the ring. Skipping a
    // shard that is marked unhealthy would leave its copy behind, and the
    // deleted chunk would reappear in search results once it recovers.
    // Deletes are idempotent, so the caller can simply retry later.
    const auto nodes = hash_ring_.get_all_nodes();
    if (nodes.empty()) {
        response = R"({"status":"error","code":"UPSTREAM_FAILED","message":"No database nodes"})";
        return true;
    }
    if (healthy_nodes(nodes).size() != nodes.size()) {
        response = R"({"status":"error","code":"UPSTREAM_FAILED","message":"A shard is unavailable; delete not applied, retry later"})";
        return true;
    }

    int successes = 0;
    for (const auto& tgt : nodes) {
        std::string node_response;
        if (send_to_node(tgt, raw_request, node_response)) {
            try {
                if (json::parse(node_response).value("status", "") == "ok") {
                    successes++;
                }
            } catch (...) {
                // Unparseable response: treat as failure.
            }
        }
    }

    // A broadcast delete must succeed on every shard before we report
    // success to the caller. Partial deletes leave the system in an
    // inconsistent state where a document can still be found on a shard that
    // did not acknowledge the deletion.
    if (successes < static_cast<int>(nodes.size())) {
        response = R"({"status":"error","code":"UPSTREAM_FAILED","message":"Not all upstreams acknowledged delete"})";
        return true;
    }

    json resp;
    resp["status"] = "ok";
    response = resp.dump();
    return true;
}
