# Vercel Deployment Guide (Frontend)

The React SPA is hosted on Vercel and talks directly to the production API
gateway over HTTPS.

## Prerequisites
- GitHub repository connected to Vercel
- The serverless stack deployed (see `docs/AWS_SERVERLESS.md`); its
  `GatewayUrl` output is the API URL

## Quick Deploy

1. **Connect the repository**
   - Go to https://vercel.com/new
   - Import the GitHub repository
   - Set the root directory to `frontend`

2. **Build settings** (Vercel auto-detects Vite; these are the defaults)
   - Framework Preset: **Vite**
   - Build Command: `npm run build`
   - Output Directory: `dist`
   - Install Command: `npm install`

3. **Environment variables** (Project Settings → Environment Variables)

   | Variable | Value | Notes |
   |----------|-------|-------|
   | `VITE_API_URL` | `GatewayUrl` output of `legal-rag-prod` (`https://<id>.lambda-url.ap-south-1.on.aws`) | Production, Preview, Development |
   | `VITE_API_KEY` | _(your API key)_ | **Only if** `API_KEY` is set on the gateway |

   `VITE_*` variables are baked into the bundle at build time, so redeploy
   after changing them.

4. **Deploy** — Vercel auto-detects Vite and builds the project.

## Post-Deploy Verification

1. Open the deployment URL.
2. Ask a question and confirm the answer renders with citations.
3. Check the browser Network tab: requests go to the Lambda Function URL.
   The first request after an idle period can take a few seconds (cold start).

## CORS

CORS is configured on the Lambda Function URL (not in the app). The allowed
origin comes from the `CORS_ORIGIN` repository variable (default
`https://distributed-legal-rag.vercel.app`) and is applied on the next deploy.

## Troubleshooting

### CORS errors
- Confirm the `CORS_ORIGIN` variable matches the Vercel origin exactly
  (scheme + host, no trailing slash), then re-run the deploy workflow.

### API connection errors
- Verify `VITE_API_URL` points at the `GatewayUrl` output.
- `curl <GatewayUrl>/health` should return 200 once a corpus has been ingested.

## Git Integration

Vercel's built-in Git integration deploys on every push to `main` and creates
preview deployments for pull requests. No extra workflow is required. If you
prefer an explicit workflow, see `.github/workflows/deploy.yml` for the
backend build/deploy pattern.
