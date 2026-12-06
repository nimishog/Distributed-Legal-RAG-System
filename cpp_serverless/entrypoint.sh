#!/bin/sh
# Inside Lambda the runtime API is provided; locally, wrap the bootstrap in
# the Runtime Interface Emulator so it serves the Lambda invoke API on :8080.
if [ -z "${AWS_LAMBDA_RUNTIME_API}" ]; then
    exec /usr/local/bin/aws-lambda-rie /var/runtime/bootstrap
fi
exec /var/runtime/bootstrap
