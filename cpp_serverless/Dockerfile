# ==========================================
# Serverless C++ tier: router + shard Lambda image (x86_64)
# Build context: repository root (needs cpp_database/, cpp_router/, cpp_serverless/)
#   docker build -f cpp_serverless/Dockerfile -t legal-rag-cpp-serverless .
# One image serves both roles; select with ROLE=router|shard.
# ==========================================

FROM amazonlinux:2023 AS deps

RUN dnf install -y gcc-c++ cmake git make tar xz libcurl-devel openssl-devel zlib-devel \
    && dnf clean all

ARG AWS_LAMBDA_CPP_VERSION=v1.0.1

WORKDIR /deps
# Lambda runtime client (custom runtime API) -- a small library. AWS calls
# themselves (lambda:Invoke, s3:GetObject) are SigV4-signed by libcurl, so the
# much larger aws-sdk-cpp is not needed.
RUN git config --global http.version HTTP/1.1 \
    && for attempt in 1 2 3 4 5; do \
         rm -rf aws-lambda-cpp; \
         git clone --depth 1 --branch ${AWS_LAMBDA_CPP_VERSION} https://github.com/awslabs/aws-lambda-cpp.git && break; \
         echo "clone attempt ${attempt} failed, retrying" >&2; sleep $((attempt * 5)); \
       done \
    && cmake -S aws-lambda-cpp -B aws-lambda-cpp/build \
         -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DCMAKE_INSTALL_PREFIX=/opt/deps \
    && cmake --build aws-lambda-cpp/build -j"$(nproc)" \
    && cmake --install aws-lambda-cpp/build \
    && rm -rf aws-lambda-cpp

FROM deps AS build
WORKDIR /src
COPY cpp_database/include cpp_database/include
COPY cpp_database/src cpp_database/src
COPY cpp_router/include cpp_router/include
COPY cpp_router/src cpp_router/src
COPY cpp_serverless/CMakeLists.txt cpp_serverless/CMakeLists.txt
COPY cpp_serverless/include cpp_serverless/include
COPY cpp_serverless/src cpp_serverless/src
COPY cpp_serverless/tests cpp_serverless/tests
# Builds the Lambda bootstrap and runs the unit tests (including the SigV4 /
# HTTP client tests against a local server) on the exact runtime OS, so a
# broken client never produces an image.
RUN cmake -S cpp_serverless -B build \
        -DCMAKE_BUILD_TYPE=Release -DBUILD_LAMBDA=ON -DBUILD_TESTS=ON -DCMAKE_PREFIX_PATH=/opt/deps \
    && cmake --build build -j"$(nproc)" --target bootstrap shard_builder run_tests run_http_tests \
    && ctest --test-dir build --output-on-failure \
    && strip build/bootstrap build/shard_builder

FROM amazonlinux:2023

# Runtime Interface Emulator: lets the same image run outside Lambda (local
# parity tests via docker-compose). Unused when AWS_LAMBDA_RUNTIME_API is set.
ARG RIE_VERSION=v1.22
ADD https://github.com/aws/aws-lambda-runtime-interface-emulator/releases/download/${RIE_VERSION}/aws-lambda-rie /usr/local/bin/aws-lambda-rie

COPY --from=build /src/build/bootstrap /var/runtime/bootstrap
COPY --from=build /src/build/shard_builder /usr/local/bin/shard_builder
COPY cpp_serverless/entrypoint.sh /entrypoint.sh
RUN chmod 0755 /usr/local/bin/aws-lambda-rie /entrypoint.sh /var/runtime/bootstrap

ENTRYPOINT ["/entrypoint.sh"]
