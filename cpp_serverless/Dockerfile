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
ARG AWS_SDK_CPP_VERSION=1.11.400

WORKDIR /deps
# Lambda runtime client (custom runtime API).
RUN git clone --depth 1 --branch ${AWS_LAMBDA_CPP_VERSION} https://github.com/awslabs/aws-lambda-cpp.git \
    && cmake -S aws-lambda-cpp -B aws-lambda-cpp/build \
         -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DCMAKE_INSTALL_PREFIX=/opt/deps \
    && cmake --build aws-lambda-cpp/build -j"$(nproc)" \
    && cmake --install aws-lambda-cpp/build \
    && rm -rf aws-lambda-cpp

# AWS SDK: only the Lambda and S3 clients, static. The recursive clone (CRT
# submodules) is large; HTTP/1.1 plus retries survives flaky connections that
# reset long HTTP/2 streams.
RUN git config --global http.version HTTP/1.1 \
    && for attempt in 1 2 3 4 5; do \
         rm -rf aws-sdk-cpp; \
         git clone --depth 1 --branch ${AWS_SDK_CPP_VERSION} --recurse-submodules --shallow-submodules \
             https://github.com/aws/aws-sdk-cpp.git && break; \
         echo "clone attempt ${attempt} failed, retrying" >&2; sleep $((attempt * 10)); \
       done \
    && test -f aws-sdk-cpp/CMakeLists.txt \
    && cmake -S aws-sdk-cpp -B aws-sdk-cpp/build \
         -DCMAKE_BUILD_TYPE=Release -DBUILD_ONLY="lambda;s3" -DBUILD_SHARED_LIBS=OFF \
         -DENABLE_TESTING=OFF -DAUTORUN_UNIT_TESTS=OFF -DCPP_STANDARD=17 \
         -DCMAKE_INSTALL_PREFIX=/opt/deps \
    && cmake --build aws-sdk-cpp/build -j"$(nproc)" \
    && cmake --install aws-sdk-cpp/build \
    && rm -rf aws-sdk-cpp

FROM deps AS build
WORKDIR /src
COPY cpp_database/include cpp_database/include
COPY cpp_database/src cpp_database/src
COPY cpp_router/include cpp_router/include
COPY cpp_router/src cpp_router/src
COPY cpp_serverless/CMakeLists.txt cpp_serverless/CMakeLists.txt
COPY cpp_serverless/include cpp_serverless/include
COPY cpp_serverless/src cpp_serverless/src
RUN cmake -S cpp_serverless -B build \
        -DCMAKE_BUILD_TYPE=Release -DBUILD_LAMBDA=ON -DBUILD_TESTS=OFF -DCMAKE_PREFIX_PATH=/opt/deps \
    && cmake --build build -j"$(nproc)" --target bootstrap shard_builder \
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
