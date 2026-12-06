#include "server.hpp"
#include "vector_math.hpp"
#include "storage.hpp"
#include "ops.hpp"
#include <cerrno>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <sys/time.h>
#include <unistd.h>
#include <cstring>
#include <cstdio>
#include <cctype>
#include <iostream>
#include <nlohmann/json.hpp>
#include <thread>
#include <chrono>

using json = nlohmann::json;

namespace {

// Read exactly n bytes, looping over short reads.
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

}  // namespace

Server::Server(int port, StoragePtr storage, size_t worker_threads, size_t max_queue_size)
    : port_(port), server_fd_(-1), storage_(std::move(storage)), pool_(worker_threads, max_queue_size), running_(false) {}

Server::~Server() {
    stop();
}

bool Server::start() {
    server_fd_ = socket(AF_INET, SOCK_STREAM, 0);
    if (server_fd_ == -1) {
        std::cerr << "Failed to create socket" << std::endl;
        return false;
    }

    int opt = 1;
    if (setsockopt(server_fd_.load(), SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt)) < 0) {
        std::cerr << "Failed to set socket options" << std::endl;
        return false;
    }

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = INADDR_ANY;
    addr.sin_port = htons(port_);

    if (::bind(server_fd_.load(), (sockaddr*)&addr, sizeof(addr)) < 0) {
        std::cerr << "Failed to bind to port " << port_ << std::endl;
        return false;
    }

    if (::listen(server_fd_.load(), 128) < 0) {
        std::cerr << "Failed to listen" << std::endl;
        return false;
    }

    running_ = true;
    std::cout << "Database server listening on port " << port_ << std::endl;
    run_accept_loop();
    return true;
}

void Server::request_stop() {
    // Async-signal-safe: only an atomic store and shutdown(2), both of which
    // may be called from a signal handler. shutdown() wakes the blocked
    // accept() so run_accept_loop() returns and start() unwinds normally.
    running_ = false;
    const int fd = server_fd_;
    if (fd != -1) {
        ::shutdown(fd, SHUT_RDWR);
    }
}

void Server::stop() {
    running_ = false;
    if (server_fd_ != -1) {
        ::close(server_fd_.load());
        server_fd_ = -1;
    }
    
    // Wait for thread pool to finish processing (with timeout)
    auto deadline = std::chrono::steady_clock::now() + shutdown_timeout_;
    while (pool_.queue_size() > 0) {
        if (std::chrono::steady_clock::now() > deadline) {
            std::cerr << "Shutdown timeout reached, forcing stop" << std::endl;
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
}

void Server::run_accept_loop() {
    while (running_) {
        sockaddr_in client_addr{};
        socklen_t client_len = sizeof(client_addr);
        int client_fd = ::accept(server_fd_.load(), (sockaddr*)&client_addr, &client_len);
        if (client_fd < 0) {
            if (!running_) break;
            if (errno == EINTR) continue;
            std::cerr << "Accept error: " << std::strerror(errno) << std::endl;
            // Back off instead of spinning (e.g. EMFILE under load).
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
            continue;
        }

        if (!pool_.enqueue([this, client_fd]() {
                handle_client(client_fd);
            })) {
            // Queue full: reject the connection and always close the fd so it
            // is not leaked.
            std::string err = R"({"status":"error","code":"TOO_MANY_REQUESTS","message":"Server busy"})";
            write_frame(client_fd, err);
            close(client_fd);
        }
    }
}

void Server::handle_client(int client_fd) {
    // Bound how long an idle client may hold a worker thread. Persistent
    // connections are still supported; the router reconnects transparently.
    struct timeval tv{30, 0};
    setsockopt(client_fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));

    while (running_) {
        std::string request;
        if (!read_frame(client_fd, request)) {
            break;
        }

        std::string response;
        process_request(request, response);

        if (!write_frame(client_fd, response)) {
            break;
        }
    }
    close(client_fd);
}

bool Server::read_frame(int fd, std::string& payload) {
    uint32_t len = 0;
    if (!read_all(fd, &len, sizeof(len))) return false;

    len = __builtin_bswap32(len);
    if (len > 16 * 1024 * 1024) {
        return false;
    }

    payload.resize(len);
    if (len > 0 && !read_all(fd, &payload[0], len)) return false;
    return true;
}

bool Server::write_frame(int fd, const std::string& payload) {
    uint32_t len = __builtin_bswap32(static_cast<uint32_t>(payload.size()));
    if (!write_all(fd, &len, sizeof(len))) return false;
    if (!payload.empty() && !write_all(fd, payload.data(), payload.size())) return false;
    return true;
}

void Server::process_request(const std::string& request, std::string& response) {
    response = handle_request(request, *storage_);
}
