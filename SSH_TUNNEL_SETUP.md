# SSH Tunnel Setup for Monitor ERP Testing

This document explains how to set up SSH tunnels to access the Monitor ERP test server through the development server for API testing with Postman and other HTTP clients.

## Overview

The Monitor ERP test server (`80.95.130.234:8001`) is only accessible from the internal network. We use the development server (`89.116.23.241`) as a jump host to create secure tunnels.

## Recommended Setup: SOCKS Proxy + HTTP Proxy Converter

**This is the proven working method for Postman and most HTTP clients.**

### Why This Method Works Best

Many applications (including Postman) don't support SOCKS proxies directly, but work perfectly with HTTP proxies. We use `hpts` to convert SOCKS to HTTP proxy.

```
Postman → HTTP Proxy (hpts) → SOCKS Proxy (SSH) → Dev Server → Monitor ERP
```

### Setup Steps

#### 1. Install hpts (HTTP Proxy Tunnel Server)

```bash
# Install hpts via npm
npm install -g hpts

# Verify installation
hpts --help
```

#### 2. Start SSH SOCKS Proxy

```bash
# Create SOCKS proxy on port 1080
ssh -D 1080 dev@89.116.23.241
```

Keep this terminal running.

#### 3. Start hpts Converter

In a new terminal:

```bash
# Convert SOCKS proxy to HTTP proxy on port 3128
hpts -s 127.0.0.1:1080 -p 3128
```

This creates an HTTP proxy at `localhost:3128` that forwards through your SOCKS proxy.

#### 4. Configure Postman

1. Open **Postman Settings** → **Proxy**
2. Enable **"Use custom proxy configuration"**
3. Set **HTTP Proxy:** `localhost:3128`
4. Set **HTTPS Proxy:** `localhost:3128`
5. Leave **Proxy Bypass** empty (or add exceptions if needed)

#### 5. Test API Access

In Postman, you can now directly access:
- **Base URL:** `http://80.95.130.234:8001`
- **API Endpoints:** `http://80.95.130.234:8001/api/v1/health`
- **Login:** `http://80.95.130.234:8001/fi/42/api/v1/Login`

### Alternative Method: Direct Port Forwarding

**Use this when:** You want a simpler setup and only need access to Monitor ERP.

```bash
ssh -L 8080:80.95.130.234:8001 dev@89.116.23.241
```

Then in Postman use: `http://localhost:8080/api/v1/...`

**Note:** This method works but is less flexible than the SOCKS + hpts approach.

## Postman Testing Workflow

### Complete Step-by-Step Process

1. **Start SSH SOCKS tunnel:**
   ```bash
   ssh -D 1080 dev@89.116.23.241
   ```

2. **Start hpts converter (new terminal):**
   ```bash
   hpts -s 127.0.0.1:1080 -p 3128
   ```

3. **Configure Postman proxy settings:**
   - HTTP Proxy: `localhost:3128`
   - HTTPS Proxy: `localhost:3128`

4. **Test connectivity:**
   - GET `http://80.95.130.234:8001/`
   - GET `http://80.95.130.234:8001/api/v1/health`

5. **API Testing Examples:**
   ```
   # Login endpoint
   POST http://80.95.130.234:8001/fi/42/api/v1/Login
   Content-Type: application/json
   {
     "username": "your_username",
     "password": "your_password"
   }
   
   # Health check
   GET http://80.95.130.234:8001/api/v1/health
   
   # Customer orders (if authenticated)
   GET http://80.95.130.234:8001/fi/42/api/v1/Sales/CustomerOrders
   ```

### Troubleshooting Common Issues

#### hpts Command Not Found
```bash
# Install hpts
npm install -g hpts

# If npm not available, use alternative converter
python3 -c "
import http.server, socketserver, socks, socket
socks.set_default_proxy(socks.SOCKS5, '127.0.0.1', 1080)
socket.socket = socks.socksocket
# Simple HTTP proxy server code here
"
```

#### Connection Refused in Postman
1. **Check SOCKS tunnel is running:**
   ```bash
   netstat -an | grep 1080
   ```

2. **Check hpts is running:**
   ```bash
   netstat -an | grep 3128
   ```

3. **Test tunnel with curl:**
   ```bash
   curl --proxy http://localhost:3128 http://80.95.130.234:8001/
   ```

#### SSH Connection Drops
```bash
# Use keep-alive options
ssh -D 1080 -o ServerAliveInterval=60 -o ServerAliveCountMax=3 dev@89.116.23.241
```

## Tunnel Management

### Background Tunnel (Daemon Mode)

To run the tunnel in the background:

```bash
# Start tunnel in background
ssh -fN -L 8080:80.95.130.234:8001 dev@89.116.23.241

# Check if tunnel is running
ps aux | grep "ssh.*8080"
netstat -an | grep 8080

# Kill background tunnel
pkill -f "ssh.*8080"
```

### Multiple Tunnels

If you need access to multiple services:

```bash
# Multiple local forwards
ssh -L 8080:80.95.130.234:8001 \
    -L 8081:other-service.internal:8001 \
    dev@89.116.23.241

# Or use SOCKS proxy for everything
ssh -D 1080 dev@89.116.23.241
```

## Security Notes

### SSH Key Authentication (Recommended)

Instead of password authentication, set up SSH keys:

```bash
# Generate key pair (if you don't have one)
ssh-keygen -t ed25519 -C "your-email@company.com"

# Copy public key to dev server
ssh-copy-id dev@89.116.23.241

# Test key-based login
ssh dev@89.116.23.241
```

### SSH Config File

Create `~/.ssh/config` for easier connection:

```
Host monitor-dev
    HostName 89.116.23.241
    User dev
    IdentityFile ~/.ssh/id_ed25519
    
Host monitor-tunnel
    HostName 89.116.23.241
    User dev
    IdentityFile ~/.ssh/id_ed25519
    LocalForward 8080 80.95.130.234:8001
```

Then use:
```bash
# Simple connection
ssh monitor-dev

# Tunnel with predefined config
ssh monitor-tunnel
```

## Troubleshooting

### Common Issues

1. **Port already in use:**
   ```bash
   # Find what's using the port
   lsof -i :8080
   
   # Kill the process or use different port
   ssh -L 8081:80.95.130.234:8001 dev@89.116.23.241
   ```

2. **Connection refused:**
   ```bash
   # Check if dev server can reach Monitor ERP
   ssh dev@89.116.23.241 "curl -I 80.95.130.234:8001"
   ```

3. **SSH connection drops:**
   ```bash
   # Use keep-alive options
   ssh -o ServerAliveInterval=60 -o ServerAliveCountMax=3 \
       -L 8080:80.95.130.234:8001 dev@89.116.23.241
   ```

### Testing the Tunnel

```bash
# 1. Start tunnel
ssh -L 8080:80.95.130.234:8001 dev@89.116.23.241

# 2. In another terminal, test connectivity
curl -v http://localhost:8080/

# 3. Test with your application
python -c "
import requests
resp = requests.get('http://localhost:8080/api/v1/health')
print(f'Status: {resp.status_code}')
print(f'Response: {resp.text}')
"
```

## Integration with This Project

### Environment Variables for Tunnel Testing

```bash
# .env file for tunnel testing
MONITOR_USERNAME=test_user
MONITOR_PASSWORD=test_password
MONITOR_WOO_CONFIG=config/tunnel-test.json
```

### Docker Compose with Tunnel

```yaml
# docker-compose.tunnel.yml
services:
  monitor-woo-api:
    build: .
    ports:
      - "8000:8000"
    environment:
      MONITOR_USERNAME: ${MONITOR_USERNAME}
      MONITOR_PASSWORD: ${MONITOR_PASSWORD}
      MONITOR_WOO_CONFIG: /app/config/tunnel-test.json
    volumes:
      - ./config/tunnel-test.json:/app/config/tunnel-test.json:ro
    # Use host networking to access tunnel on localhost:8080
    network_mode: host
```

### Testing Workflow

1. **Start SSH tunnel:**
   ```bash
   ssh -L 8080:80.95.130.234:8001 dev@89.116.23.241
   ```

2. **Set up environment:**
   ```bash
   export MONITOR_USERNAME="your_test_user"
   export MONITOR_PASSWORD="your_test_password"
   ```

3. **Run tests against tunneled endpoint:**
   ```bash
   pytest tests/ -v --tb=short
   ```

4. **Test API manually:**
   ```bash
   # Start the API server
   python -m monitor_woo.api

   # In another terminal, test transformation with auto-post
   curl -X POST http://localhost:8000/transform \
        -H "Content-Type: application/json" \
        -d @woocommerce-order-created.json
   ```

## Quick Reference

| Command | Purpose |
|---------|---------|
| `ssh -L 8080:80.95.130.234:8001 dev@89.116.23.241` | Direct tunnel to Monitor ERP |
| `ssh -D 1080 dev@89.116.23.241` | SOCKS proxy for flexible access |
| `ssh -fN -L 8080:80.95.130.234:8001 dev@89.116.23.241` | Background tunnel |
| `ps aux \| grep ssh` | Check running tunnels |
| `netstat -an \| grep 8080` | Check if port is listening |
| `curl http://localhost:8080/` | Test tunnel connectivity |

## Integration with This Project

Once you've confirmed the Monitor ERP API is accessible via Postman, you can run this project's integration tests:

```bash
# Set environment variables for testing
export MONITOR_USERNAME="your_username"
export MONITOR_PASSWORD="your_password"

# The project will use these standard environment variables
# No need to modify config files - they use fixed env var names
```

### Creating Test Config (Optional)

For local development with tunnel, create `config/tunnel-test.json`:
```json
{
  "extensions": {
    "monitorClient": {
      "baseUrl": "http://localhost:8080",
      "languageCode": "fi", 
      "companyNumber": "42",
      "autoPost": true
    }
  }
}
```

### Running Integration Tests

```bash
# With tunnel active (either method)
python -m pytest tests/ -v

# Or run the example
python src/run_example.py --config config/tunnel-test.json
```

## Summary

- **SOCKS + hpts method** is preferred for Postman testing as it provides full HTTP proxy compatibility
- **Local port forwarding** can be used for direct application testing but doesn't work with Postman
- Both methods require the SSH tunnel to remain active during testing
- The Monitor ERP server (80.95.130.234:8001) is only accessible via the dev server (89.116.23.241)
- This project uses standard environment variables (`MONITOR_USERNAME`, `MONITOR_PASSWORD`) - no configuration needed

## Security Considerations

- SSH keys are preferred over password authentication
- Keep tunnel connections active only during testing
- Monitor ERP credentials should be stored securely (not in config files)
- Use different credentials for development vs production testing
