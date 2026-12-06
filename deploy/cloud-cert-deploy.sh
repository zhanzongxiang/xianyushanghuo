#!/bin/sh
set -eu
install -d -m 700 /root/certs/xianyu-cloud-ip
install -m 644 /etc/letsencrypt/live/xianyu-cloud-ip/fullchain.pem /root/certs/xianyu-cloud-ip/fullchain.pem
install -m 600 /etc/letsencrypt/live/xianyu-cloud-ip/privkey.pem /root/certs/xianyu-cloud-ip/privkey.pem
docker exec web-nginx nginx -t
docker exec web-nginx nginx -s reload
