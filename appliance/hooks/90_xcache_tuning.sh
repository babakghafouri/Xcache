#!/bin/bash
set -euo pipefail
[[ "${XCACHE_WORKER_CONNECTIONS}" =~ ^[0-9]+$ ]]
[[ "${XCACHE_THREAD_COUNT}" =~ ^[0-9]+$ ]]
grep -q 'worker_connections 4096;' /etc/nginx/nginx.conf
sed -i "s/worker_connections 4096;/worker_connections ${XCACHE_WORKER_CONNECTIONS};/" /etc/nginx/nginx.conf
printf '\nworker_rlimit_nofile 262144;\nthread_pool default threads=%s max_queue=8192;\n' "${XCACHE_THREAD_COUNT}" >> /etc/nginx/workers.conf
nginx -t
