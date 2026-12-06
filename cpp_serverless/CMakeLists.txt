cmake_minimum_required(VERSION 3.16)
project(LegalRagServerless VERSION 1.0 LANGUAGES CXX)

# Serverless C++ tier: shard/router Lambda bootstrap + the offline
# shard_builder CLI. Reuses the database and router sources directly (no
# copies), so both deployment modes share the protocol, storage and merge
# logic.

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(BUILD_LAMBDA "Build the Lambda bootstrap (needs aws-lambda-cpp + libcurl)" OFF)
option(BUILD_TESTS "Build unit tests" ON)

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    # AVX2/FMA: the shard scan uses vector_math's AVX2 dot product. Lambda
    # x86_64 hosts support AVX2.
    set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -Wall -Wextra -O3 -mavx2 -mfma")
endif()

set(REPO_ROOT ${CMAKE_CURRENT_SOURCE_DIR}/..)
set(DB_DIR ${REPO_ROOT}/cpp_database)
set(ROUTER_DIR ${REPO_ROOT}/cpp_router)

find_package(Threads REQUIRED)
find_package(OpenSSL REQUIRED)  # SHA-256 for the consistent-hash ring

set(CMAKE_POLICY_VERSION_MINIMUM 3.5)
include(FetchContent)
FetchContent_Declare(
    nlohmann_json
    URL https://github.com/nlohmann/json/releases/download/v3.11.2/json.tar.xz
    URL_HASH SHA256=8c4b26bf4b422252e13f332bc5e388ec0ab5c3443d24399acb675e68278d341f
)
FetchContent_MakeAvailable(nlohmann_json)

# Core logic shared by every target here.
add_library(rag_core STATIC
    ${DB_DIR}/src/ops.cpp
    ${DB_DIR}/src/in_memory_storage.cpp
    ${DB_DIR}/src/snapshot.cpp
    ${DB_DIR}/src/vector_math.cpp
    ${ROUTER_DIR}/src/hash_ring.cpp
    ${ROUTER_DIR}/src/merge.cpp
    src/shard_assignment.cpp
    src/lambda_core.cpp
)
target_include_directories(rag_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
    ${DB_DIR}/include
    ${ROUTER_DIR}/include
)
target_link_libraries(rag_core PUBLIC nlohmann_json::nlohmann_json OpenSSL::Crypto Threads::Threads)

add_executable(shard_builder src/shard_builder.cpp)
target_link_libraries(shard_builder PRIVATE rag_core)

# AWS calls (lambda:Invoke, s3:GetObject) are signed by our own SigV4 code
# (src/sigv4.cpp, OpenSSL) and sent with libcurl -- no aws-sdk-cpp. The only
# libcurl feature beyond plain HTTP we rely on is the URL API (7.62+).
add_library(sigv4 STATIC src/sigv4.cpp)
target_include_directories(sigv4 PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_link_libraries(sigv4 PUBLIC OpenSSL::Crypto)

if(BUILD_LAMBDA)
    find_package(CURL 7.62 REQUIRED)
else()
    find_package(CURL 7.62 QUIET)
endif()

if(CURL_FOUND)
    add_library(aws_http STATIC src/aws_http.cpp)
    target_include_directories(aws_http PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
    target_link_libraries(aws_http PUBLIC sigv4 CURL::libcurl)
else()
    message(STATUS "libcurl development files not found: skipping aws_http and its tests")
endif()

if(BUILD_LAMBDA)
    find_package(aws-lambda-runtime REQUIRED)
    add_executable(bootstrap src/lambda_main.cpp)
    target_link_libraries(bootstrap PRIVATE rag_core aws_http AWS::aws-lambda-runtime)
endif()

if(BUILD_TESTS)
    FetchContent_Declare(
        googletest
        URL https://github.com/google/googletest/archive/609281088cfefc76f9d0ce82e1ff6c30cc3591e5.zip
    )
    set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
    FetchContent_MakeAvailable(googletest)
    enable_testing()

    add_executable(run_tests tests/test_shard_assignment.cpp tests/test_lambda_core.cpp tests/test_sigv4.cpp)
    target_link_libraries(run_tests PRIVATE rag_core sigv4 gtest_main)
    add_test(NAME ServerlessTests COMMAND run_tests)

    if(CURL_FOUND)
        add_executable(run_http_tests tests/test_aws_http.cpp)
        target_link_libraries(run_http_tests PRIVATE aws_http OpenSSL::Crypto Threads::Threads gtest_main)
        add_test(NAME AwsHttpTests COMMAND run_http_tests)
    endif()
endif()
