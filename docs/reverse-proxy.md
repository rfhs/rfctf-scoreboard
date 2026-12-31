# Reverse proxy

The scoreboard speaks plain HTTP on `127.0.0.1:8000`. For nginx:

```nginx
server {
    listen 80;
    server_name scoreboard.rfhackers.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name scoreboard.rfhackers.com;
    # ssl_certificate and ssl_certificate_key

    add_header Strict-Transport-Security "max-age=63072000" always;
    add_header X-Frame-Options SAMEORIGIN always;
    add_header X-Content-Type-Options nosniff always;

    client_max_body_size 512M;   # imports and challenge files

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
    }

    # Notifications: one request that stays open
    location /events {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_read_timeout 1h;
    }
}
```

Don't let nginx or a CDN cache anything but `/themes/`, as the other pages depend on who is logged in.

`REVERSE_PROXY=true` in `scoreboard.env` makes CTFd believe these headers, for exactly one proxy. With more in front, such as a CDN, give the number of proxies for each header, as in `REVERSE_PROXY=2,2,1,1,0`: for, proto, host, port, prefix. Without it, CTFd builds links, such as the ones in emails, with the wrong scheme.

If an old scoreboard's configuration is still there, remove its `location /vm` block, which led to the old VM handler.
