# Monitor ERP Credential Configuration Design

## Design Decision Summary

This document explains the credential configuration approach for connecting to Monitor ERP.

## Final Design: Standard Environment Variables

**Zero Configuration**: The `monitorClient` extension reads credentials from standard environment variables:
- `MONITOR_USERNAME`: Monitor ERP username
- `MONITOR_PASSWORD`: Monitor ERP password

### Example Configuration

```json
{
  "extensions": {
    "monitorClient": {
      "baseUrl": "https://monitor.example/api",
      "companyNumber": "42",
      "autoPost": true
    }
  }
}
```

### Runtime Setup

```bash
# Set standard environment variables
export MONITOR_USERNAME="username@company.com"
export MONITOR_PASSWORD="secure-password"

# Start the application
python -m monitor_woo.api
```

## Benefits of This Design

### 1. **Maximum Simplicity**
- Zero credential configuration required in config files
- Standard environment variable names everyone expects
- Cannot be misconfigured (no variable name options)

### 2. **Security**
- No credentials stored in configuration files
- Reduces risk of accidental commit to version control
- Follows 12-factor app principles

### 3. **Convention over Configuration**
- Uses standard `MONITOR_USERNAME` and `MONITOR_PASSWORD` names
- No flexibility to "configure" different env var names (unnecessary complexity)
- Predictable for all deployments

### 4. **Operational Excellence**
- Works with any secret management system that can populate environment variables
- Docker/Kubernetes friendly (secrets can be mounted as env vars)
- Easy to rotate credentials without touching config files
- CI/CD pipelines can manage secrets separately from code

### ✅ Final Simplified Design
```json
// ACCEPTED: Zero credential configuration
{
  "baseUrl": "https://monitor.example/api",
  "companyNumber": "42",
  "autoPost": true
  // Credentials always read from MONITOR_USERNAME and MONITOR_PASSWORD
}
```

## Docker/Kubernetes Integration

### Docker Compose with Environment Variables
```yaml
services:
  monitor-woo-api:
    image: monitor-woo-api
    environment:
      - MONITOR_USERNAME=${MONITOR_USERNAME}
      - MONITOR_PASSWORD=${MONITOR_PASSWORD}
```

### Kubernetes with Secrets
```yaml
apiVersion: v1
kind: Secret
metadata:
  name: monitor-credentials
type: Opaque
stringData:
  username: "user@company.com"
  password: "secure-password"
---
apiVersion: apps/v1
kind: Deployment
spec:
  template:
    spec:
      containers:
      - name: api
        env:
        - name: MONITOR_USERNAME
          valueFrom:
            secretKeyRef:
              name: monitor-credentials
              key: username
        - name: MONITOR_PASSWORD
          valueFrom:
            secretKeyRef:
              name: monitor-credentials
              key: password
```

## Error Handling

The implementation provides a clear error message when credentials are missing:

```
Missing Monitor credentials: environment variables MONITOR_USERNAME and MONITOR_PASSWORD must be set
```

## Schema Validation

The JSON schema no longer needs credential-related fields:

```json
{
  "monitorClientConfig": {
    "type": "object",
    "required": ["baseUrl", "companyNumber"],
    "properties": {
      "baseUrl": {"type": "string", "format": "uri"},
      "companyNumber": {"type": "string"},
      "autoPost": {"type": "boolean", "default": false}
    }
  }
}
```

Credentials are handled entirely at runtime through standard environment variables - no configuration needed!
