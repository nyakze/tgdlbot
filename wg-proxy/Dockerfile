FROM alpine:3

# Optional egress for the bot: a SOCKS5 proxy riding a WireGuard tunnel to a
# remote peer (e.g. a home connection with a residential IP). yt-dlp retries
# YouTube through it when the datacenter IP gets bot-checked.
#
# The WireGuard config (with the private key) is mounted at runtime from
# ./data/wg/*.conf — it must never be baked into the image or committed.
#
# microsocks is not packaged in Alpine repos, so it is built from source.
RUN apk add --no-cache wireguard-tools iproute2 git build-base \
 && git clone --depth 1 https://github.com/rofl0r/microsocks.git /tmp/microsocks \
 && make -C /tmp/microsocks \
 && cp /tmp/microsocks/microsocks /usr/local/bin/microsocks \
 && apk del git build-base \
 && rm -rf /tmp/microsocks

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

CMD ["/entrypoint.sh"]
