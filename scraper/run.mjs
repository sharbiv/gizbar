import { createScraper } from "israeli-bank-scrapers";

async function readStdin() {
  const chunks = [];
  for await (const chunk of process.stdin) {
    chunks.push(chunk);
  }
  return Buffer.concat(chunks).toString("utf8");
}

function buildBrowserArgs(userDataDir) {
  const args = ["--disable-dev-shm-usage"];
  if (process.env.GIZBAR_IN_CONTAINER === "true") {
    args.push("--no-sandbox", "--disable-setuid-sandbox");
  }
  const proxy = process.env.HTTPS_PROXY || process.env.https_proxy;
  if (proxy) {
    args.push(`--proxy-server=${proxy}`);
  }
  if (userDataDir) {
    args.push(`--user-data-dir=${userDataDir}`);
  }
  return args;
}

async function main() {
  const input = JSON.parse(await readStdin());
  const options = {
    companyId: input.companyId,
    startDate: new Date(input.startDate),
    combineInstallments: Boolean(input.combineInstallments),
    showBrowser: Boolean(input.showBrowser),
    args: buildBrowserArgs(input.userDataDir),
  };
  if (process.env.PUPPETEER_EXECUTABLE_PATH) {
    options.executablePath = process.env.PUPPETEER_EXECUTABLE_PATH;
  }

  const scraper = createScraper(options);
  const result = await scraper.scrape(input.credentials);
  process.stdout.write(`${JSON.stringify(result)}\n`);
  process.exit(result.success ? 0 : 1);
}

main().catch((err) => {
  const payload = {
    success: false,
    errorType: "RUNNER_ERROR",
    errorMessage: err instanceof Error ? err.message : String(err),
  };
  process.stdout.write(`${JSON.stringify(payload)}\n`);
  process.exit(1);
});
