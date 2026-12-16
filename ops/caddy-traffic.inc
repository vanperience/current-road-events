# Merge inside the existing API site on Caddy 2.6.2.
# No access log and no DEBUG logging may be enabled for this path.
@currentTraffic path /v1/navigation/traffic/closures
handle @currentTraffic {
    request_body {
        max_size 1KB
    }
    reverse_proxy 127.0.0.1:8123 {
        header_up Host traffic.local
        header_up X-Traffic-Peer {http.request.remote.host}
        header_up -Authorization
        header_up -Cookie
        header_up -User-Agent
        header_up -X-Forwarded-For
        header_up -X-Real-IP
        header_up -Forwarded
        transport http {
            dial_timeout 2s
            response_header_timeout 4s
        }
    }
}

# Merge with an existing handle_errors block rather than creating a duplicate.
# In Caddy 2.6.2 a successfully handled error is logged only at DEBUG level.
handle_errors {
    @currentTrafficError path /v1/navigation/traffic/closures
    handle @currentTrafficError {
        header Content-Type application/json
        respond "{\"error\":\"traffic_unavailable\"}" 503
    }
    handle {
        # Preserve default error status/logging for other application paths.
        error "upstream unavailable" {http.error.status_code}
    }
}
