#!/bin/sh
# Bring up a WireGuard tunnel without wg-quick: wg-quick insists on writing
# net.ipv4.conf.all.src_valid_mark to /proc/sys, which is read-only in
# containers. The fwmark policy routing it sets up is not needed here — this
# network namespace exists solely to be a SOCKS5 exit via the tunnel.
set -e

CONF=/etc/wireguard/wg0.conf

ADDR=$(sed -n 's/^Address *= *//p' "$CONF" | head -1 | tr -d ' ')
MTU=$(sed -n 's/^MTU *= *//p' "$CONF" | head -1 | tr -d ' ')
EP=$(sed -n 's/^Endpoint *= *//p' "$CONF" | head -1 | tr -d ' ')
EPHOST=${EP%:*}

GW=$(ip route | awk '/^default/ {print $3; exit}')

wg-quick strip wg0 > /tmp/wg.setconf
ip link add dev wg0 type wireguard
wg setconf wg0 /tmp/wg.setconf
ip address add "$ADDR" dev wg0
ip link set mtu "${MTU:-1420}" up dev wg0

# keep the endpoint reachable outside the tunnel, then default-route into it
ip route add "$EPHOST/32" via "$GW" dev eth0
ip route replace default dev wg0

echo "wg-proxy up: $ADDR -> $EP"
exec microsocks -i 0.0.0.0 -p 1080
