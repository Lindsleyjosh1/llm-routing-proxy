# Security Notes

## Security Posture

- Fail-closed startup: service does not start without `PROXY_AUTH_TOKEN`.
- Protected endpoint access requires `x-proxy-auth`.
- Liveness/readiness endpoints are intentionally unauthenticated for operational probes.

## Header Separation Model

Proxy access control:
- `x-proxy-auth` -> validates caller access to protected endpoints.

Provider credentials (Anthropic-bound):
1. `x-anthropic-api-key`
2. `x-api-key`
3. `ANTHROPIC_API_KEY` fallback

This separation prevents accidental coupling of gateway auth and provider keys.

## Secret Handling Rules

- Never commit real secrets to git.
- Keep `.env` local only.
- Use secret manager/environment injection in deployed environments.
- Rotate all compromised keys immediately.

## Token Rotation Process

1. Generate new token/key.
2. Update secrets in target environment.
3. Restart/roll deployments.
4. Validate auth behavior and provider connectivity.
5. Revoke old tokens/keys.

## VM Secret-File Permissions

The systemd environment file must be restricted:

```bash
sudo chmod 600 /etc/llm-routing-proxy/env
sudo chown llm-proxy:llm-proxy /etc/llm-routing-proxy/env
```

Only the `llm-proxy` service user (and root) should read this file.

## VM Key Rotation Workflow

1. Generate new token/key values.
2. Edit `/etc/llm-routing-proxy/env` with the new values.
3. Restart the service: `sudo systemctl restart llm-routing-proxy`
4. Validate:
   - old token rejected (`401`)
   - new token accepted (`200` on `/metrics`)
5. Revoke old tokens/keys at the provider.

## Logging and Sensitive Data

- Logs include `request_id` for traceability.
- Do not log raw credentials or secret values.
- Review logs for request metadata only (path/model/status/latency), not PHI or secrets.
