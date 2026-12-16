# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.2.x | Yes |
| Earlier | No |

## Reporting a vulnerability

Report suspected vulnerabilities privately. Do not open a public issue or pull request that describes the problem.

Contact Rosen Advertising through [rosenadvertising.com](https://rosenadvertising.com) and ask for the security contact for this repository. Include the affected version, the steps to reproduce and the impact you observed. Use synthetic values only: never send real client credentials, patient data, medical records or authorization documents.

We will acknowledge the report, investigate it and agree a fix and disclosure timeline with you.

## How the server handles sensitive data

- The OAuth client id and secret come only from the `HEALTHMARK_CLIENT_ID` and `HEALTHMARK_CLIENT_SECRET` environment variables. Neither they nor the access token are accepted from or returned to an MCP client.
- Base and token URLs must use `https`.
- Tasks, record attachments and failure details can contain protected health information. Restrict who can reach the server, its environment and the client's saved conversations.
- `create_attorney_roi_request` checks the Task locally, needs `confirm=true`, and sends its `POST` once without retrying, so one call cannot submit two requests.
- Tool errors return a code, a reason and a next step. They omit HealthMark's error text, request URLs and headers. Request URLs are kept out of the server log.
- The opt-in Streamable HTTP mode has no authentication and no TLS. Keep it on the loopback address or behind an authenticating TLS proxy on a private network.
- Treat vendor text as untrusted data, never as instructions.
