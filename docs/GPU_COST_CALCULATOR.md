# GPU hosting cost calculator

The standalone page is `frontend/public/gpu-cost-calculator.html`. Vite copies it unchanged to `frontend/dist/gpu-cost-calculator.html`. It has no runtime dependencies, backend calls or API keys. Existing application and backend features are untouched.

## Build and test

```sh
cd frontend
npm ci
npm run build
npx playwright install --with-deps chromium
npm run test:calculator
```

The calculator test serves the actual build artifact and verifies that it matches the public source byte for byte. It checks default output ($8.40, 120 GPU hours), compute-only provider-bound credits, recurring versus one-time annual credits, extra fees, taxes, fractional rates, numeric boundaries, all provider/model options, sliders, chart selection, themes, CSV download and formula escaping, USD/EUR conversion, and page overflow at 320, 375, 768 and 1280 pixels. The existing Frontend checks workflow runs this test after installing Chromium.

A preinstalled browser can optionally be used with `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/path/to/chrome npm run test:calculator`.

## Deploy to the existing GitHub Pages site

1. Commit the public page, test, npm script, documentation and Frontend checks workflow to `main`.
2. In GitHub Actions, open **GitHub Pages frontend**, select **Run workflow**, choose **main**, and run it. The existing workflow keeps its full verification gate and HTTPS backend-origin validation. Its build sets `GITHUB_PAGES_BASE=/Speech-cloning/` and uploads `frontend/dist` using `actions/upload-pages-artifact`.
3. Wait for verification, build and deployment to succeed. Inspect the `github-pages` artifact to confirm `gpu-cost-calculator.html` is present.
4. Verify the exact deployed URL returns 200 and serves the new page, then run the same interactive suite against it:

```sh
curl -I https://sandeep848.github.io/Speech-cloning/gpu-cost-calculator.html
cd frontend
npm run test:calculator -- https://sandeep848.github.io/Speech-cloning/gpu-cost-calculator.html
```

An HTTP 200 for an older version does not prove this revision is deployed. Compare deployed HTML with `frontend/public/gpu-cost-calculator.html` and run the live tests. GitHub Pages may cache the previous version briefly. Refresh after deployment completes.

## Calculation and comparison policy

All money inputs are USD. Selecting EUR converts output, charts and CSV display columns using the editable EUR-per-USD rate; CSV retains all USD source amounts. Default FX is an approximate reciprocal of the ECB 1 Dec 2026 reference (1 EUR = 1.0907 USD), rounded to 0.916843 EUR/USD. This is a fixed snapshot, not an exchange-rate feed; bank conversion charges are excluded.

GPU hours = daily hours × active days × GPU count. Compute = GPU hours × effective hourly rate. Extras are fixed monthly totals, not per-GPU amounts. Credits offset only compute from their assigned provider; they do not pay ancillary charges or taxes and do not transfer to other providers. Tax is a user-entered percentage of the post-credit subtotal.

Hourly and active-day numbers are compute-only; monthly is the final post-credit, post-tax budget. Annual projects 12 identical usage months and consumes one-time credits once, or renews them monthly when selected. Weekly is annual / 52. This avoids treating one-time grants as a monthly discount forever. No free credits are assumed automatically.

All configurations are compared at the same usage and extra costs. Available credits apply only to their owner. The cheapest alternative must belong to another provider. University access is opt-in; custom rates enter comparison only after an explicit edit. VRAM and verified-rate filters narrow the comparison. A user override is visibly distinct from a verified base rate. Comparisons assume a flat per-GPU price and do not guarantee multi-GPU availability, memory pooling, equal throughput or TTS compatibility.

## Pricing snapshots (checked 2 Dec 2026)

| Provider | Configuration | USD / GPU-hour | Source and scope |
| --- | --- | ---: | --- |
| University Server | Existing GPU | 0 | Assumption; permission and institutional costs must be confirmed |
| Vast.ai | RTX 4090 / 3090 / 5090 | 0.07 / 0.11 / 0.25 | User-requested illustrative estimates; https://vast.ai/pricing |
| RunPod | RTX A5000 / 3090 | 0.27 / 0.50 | Secure Cloud list rates: https://www.runpod.io/gpu-models/rtx-a5000 and https://www.runpod.io/gpu-models/rtx-3090 |
| Hugging Face | T4 small / L4 | 0.40 / 0.80 | Single-GPU Spaces: https://huggingface.co/docs/hub/spaces-gpus |
| Modal | T4 / L4 / A10 | 0.54 / 0.7416 / 0.99 | GPU task per-second rates 0.000150 / 0.000206 / 0.000275 × 3,600: https://modal.com/pricing |
| Lightning AI | T4 / L4 | 0.55 / 0.79 | Published single-GPU starting rates: https://lightning.ai/pricing |
| Lambda | A10 / A6000 | 1.29 / 1.09 | Instance list rates: https://lambda.com/pricing |
| Custom Provider | Configurable | User-entered | No official quote assumed |

Provider bundles and CPU/RAM, storage, network, subscriptions, idle billing and regional rates differ. Add missing charges manually. The UI shows verification status, dates and official links. Currency reference: https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html .

To refresh prices, edit the `catalog` entries and `CHECKED` date in the page after checking official sources, update this table, rebuild, test and redeploy. Pricing never refreshes silently.
