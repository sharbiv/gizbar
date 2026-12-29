import readline from "node:readline";
import { createScraper } from "israeli-bank-scrapers";

function createLineReader() {
  const rl = readline.createInterface({
    input: process.stdin,
    crlfDelay: Infinity,
  });
  const queue = [];
  const waiters = [];
  let closed = false;

  rl.on("line", (line) => {
    if (waiters.length > 0) {
      waiters.shift().resolve(line);
    } else {
      queue.push(line);
    }
  });
  rl.on("close", () => {
    closed = true;
    while (waiters.length > 0) {
      waiters.shift().reject(new Error("stdin closed while awaiting input"));
    }
  });

  return {
    nextLine() {
      if (queue.length > 0) {
        return Promise.resolve(queue.shift());
      }
      if (closed) {
        return Promise.reject(new Error("stdin closed"));
      }
      return new Promise((resolve, reject) => waiters.push({ resolve, reject }));
    },
    close() {
      rl.close();
    },
  };
}

function buildBrowserArgs(userDataDir) {
  const args = [
    "--disable-dev-shm-usage",
    "--disable-blink-features=AutomationControlled",
    "--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  ];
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

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function installApiRequestPacer(page, minDelayMs) {
  if (!minDelayMs || minDelayMs <= 0) return;
  await page.evaluateOnNewDocument((baseDelay) => {
    const origFetch = window.fetch.bind(window);
    const staticExtRe = /\.(?:js|css|png|jpe?g|gif|svg|webp|woff2?|ttf|eot|ico|map)(?:$|\?)/i;
    let tail = Promise.resolve();
    let lastEnd = 0;

    window.fetch = function pacedFetch(input, init) {
      const url = typeof input === "string" ? input : input?.url || "";
      if (staticExtRe.test(url)) {
        return origFetch(input, init);
      }
      // Serialize non-static API fetches with baseDelay (+/- 25% human jitter) to prevent 429 bursts.
      const run = tail.then(async () => {
        const jitter = baseDelay * (0.75 + Math.random() * 0.5);
        const wait = Math.max(0, lastEnd + jitter - Date.now());
        if (wait > 0) {
          await new Promise((r) => setTimeout(r, wait));
        }
        try {
          return await origFetch(input, init);
        } finally {
          lastEnd = Date.now();
        }
      });
      tail = run.catch(() => {});
      return run;
    };
  }, minDelayMs);
}

async function inspectFrameForOtp(frame) {
  return frame.evaluate(() => {
    const collectDeep = (root, out = []) => {
      for (const el of root.querySelectorAll("*")) {
        out.push(el);
        if (el.shadowRoot) {
          collectDeep(el.shadowRoot, out);
        }
      }
      return out;
    };

    const isVisible = (el) => {
      if (!el) return false;
      const style = window.getComputedStyle(el);
      if (
        style.display === "none" ||
        style.visibility === "hidden" ||
        parseFloat(style.opacity || "1") === 0
      ) {
        return false;
      }
      const rect = el.getBoundingClientRect();
      return (
        rect.width > 4 &&
        rect.height > 4 &&
        rect.bottom > 0 &&
        rect.right > 0 &&
        rect.top < window.innerHeight &&
        rect.left < window.innerWidth
      );
    };

    const all = collectDeep(document);
    const inputs = all.filter((el) => {
      if (el.tagName !== "INPUT") return false;
      const t = (el.getAttribute("type") || "text").toLowerCase();
      if (["hidden", "checkbox", "radio", "submit", "button", "file"].includes(t)) {
        return false;
      }
      const id = (el.id || "").toLowerCase();
      const name = (el.getAttribute("name") || "").toLowerCase();
      const fcn = (el.getAttribute("formcontrolname") || "").toLowerCase();
      if (
        id === "usercode" ||
        id === "password" ||
        name === "usercode" ||
        name === "password" ||
        fcn === "usercode" ||
        fcn === "password"
      ) {
        return false;
      }
      if (el.disabled || el.readOnly) return false;
      return isVisible(el);
    });

    const buttons = all
      .filter(
        (el) =>
          (el.tagName === "BUTTON" ||
            (el.tagName === "INPUT" && el.type === "submit") ||
            el.getAttribute("role") === "button") &&
          !el.disabled &&
          isVisible(el),
      )
      .map((b) => (b.innerText || b.value || b.getAttribute("aria-label") || "").trim())
      .filter(Boolean);

    const alerts = all
      .filter(
        (el) =>
          isVisible(el) &&
          (el.getAttribute("role") === "alert" ||
            /\b(error|err|invalid|alert)\b/i.test(el.className || "")),
      )
      .map((el) => (el.innerText || "").trim())
      .filter(Boolean);

    const bodyText = (document.body?.innerText || "").replace(/\s+/g, " ");
    const phoneMatch = bodyText.match(/05\d[-*\d]{5,9}/);

    if (inputs.length > 0) {
      window.__gizbarOtpInputs = inputs;
      const splitDigits =
        inputs.length >= 4 && inputs.every((el) => Number(el.maxLength) === 1);
      return {
        stage: "OTP",
        count: inputs.length,
        splitDigits,
        hint: phoneMatch ? phoneMatch[0] : "",
        inputMeta: inputs.map((el) => ({
          id: el.id || "",
          type: el.type || "",
          fcn: el.getAttribute("formcontrolname") || "",
          placeholder: el.placeholder || "",
          maxLength: el.maxLength,
        })),
        buttons,
      };
    }

    const passVisible = isVisible(document.querySelector("#password"));
    if (passVisible && alerts.length > 0) {
      return { stage: "LOGIN_ERROR", errorText: alerts.join(" | ") };
    }

    return {
      stage: "WAITING",
      buttons,
      alerts,
      hasOtpWords: /קוד|מסרון|אימות|חד[- ]פעמי|sms|otp/i.test(bodyText),
    };
  });
}

async function findHapoalimOtpTarget(page) {
  const summaries = [];
  for (const frame of page.frames()) {
    try {
      const state = await inspectFrameForOtp(frame);
      if (state.stage === "OTP" || state.stage === "LOGIN_ERROR") {
        return { frame, state };
      }
      summaries.push({ url: frame.url(), ...state });
    } catch {
      // Ignore detached or cross-origin frames during navigation transitions.
    }
  }
  return { frame: null, state: null, summaries };
}

async function submitHapoalimOtp(page, frame, state, code, verbose) {
  const clean = code.trim();
  if (state.splitDigits) {
    const len = Math.min(clean.length, state.count);
    for (let i = 0; i < len; i += 1) {
      await frame.evaluate((idx) => {
        const el = window.__gizbarOtpInputs?.[idx];
        if (el) {
          el.focus();
          el.value = "";
        }
      }, i);
      await page.keyboard.type(clean[i], { delay: 45 });
    }
  } else {
    await frame.evaluate(() => {
      const el = window.__gizbarOtpInputs?.[0];
      if (el) {
        el.focus();
        if (typeof el.select === "function") el.select();
        el.value = "";
        el.dispatchEvent(new Event("input", { bubbles: true }));
      }
    });
    await page.keyboard.type(clean, { delay: 45 });
  }

  // Trigger Angular FormControl change/blur validation so the submit button enables.
  await frame.evaluate(() => {
    for (const el of window.__gizbarOtpInputs || []) {
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      el.dispatchEvent(new Event("blur", { bubbles: true }));
    }
  });

  await sleep(350);

  const clicked = await frame.evaluate(() => {
    const collectDeep = (root, out = []) => {
      for (const el of root.querySelectorAll("*")) {
        out.push(el);
        if (el.shadowRoot) collectDeep(el.shadowRoot, out);
      }
      return out;
    };
    const isVisible = (el) => {
      const s = window.getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return (
        s.display !== "none" &&
        s.visibility !== "hidden" &&
        parseFloat(s.opacity || "1") !== 0 &&
        r.width > 4 &&
        r.height > 4
      );
    };

    // Exclude skip-link, tooltip icons, password-eye, QR button, cookie 'X', and resend/cancel/back buttons.
    const isAuxiliaryButton = (el) => {
      const cls = (el.className || "").toLowerCase();
      const txt = (el.innerText || el.value || el.getAttribute("aria-label") || "").trim();
      if (
        cls.includes("skip-link") ||
        cls.includes("btn-information") ||
        cls.includes("password-eye")
      ) {
        return true;
      }
      if (
        txt === "X" ||
        txt === "דלג לתוכן מרכזי" ||
        txt.includes("בסריקה") ||
        /שלח|שליחה|קוד חדש|מחדש|resend|ביטול|חזור|חזרה|cancel|back|שיחה|קולי|שכחתי/i.test(txt)
      ) {
        return true;
      }
      return false;
    };

    const isClickableButton = (el) =>
      (el.tagName === "BUTTON" ||
        (el.tagName === "INPUT" && el.type === "submit") ||
        el.getAttribute("role") === "button") &&
      !el.disabled &&
      isVisible(el) &&
      !isAuxiliaryButton(el);

    const pickBestButton = (list, excludeInitialLogin) => {
      const pool = excludeInitialLogin
        ? list.filter((b) => !(b.className || "").includes("login-btn"))
        : list;
      const otpAction = pool.find((b) =>
        /אישור|המשך|אימות|continue|verify|confirm/i.test(
          `${b.innerText || ""} ${b.value || ""} ${b.getAttribute("aria-label") || ""}`,
        ),
      );
      if (otpAction) return otpAction;
      const submitTyped = pool.find(
        (b) =>
          b.getAttribute("type") === "submit" ||
          (b.className || "").includes("red-coloring-btn") ||
          /כניסה|התחבר|submit/i.test(`${b.innerText || ""} ${b.value || ""}`),
      );
      return submitTyped || null;
    };

    // Walk up from the OTP input first so we click the button inside the OTP form/modal,
    // never the background .login-btn from step 1.
    let target = null;
    const otpEl = window.__gizbarOtpInputs?.[0];
    let scope = otpEl?.closest("form, [role='dialog'], .modal, [class*='modal'], [class*='otp']") || otpEl?.parentElement;
    for (let depth = 0; scope && depth < 5 && !target; depth += 1) {
      const localButtons = collectDeep(scope).filter(isClickableButton);
      target = pickBestButton(localButtons, true);
      scope = scope.parentElement;
    }
    if (!target) {
      const allButtons = collectDeep(document).filter(isClickableButton);
      target = pickBestButton(allButtons, true) || pickBestButton(allButtons, false);
    }

    if (target) {
      target.click();
      return (target.innerText || target.value || target.className || "submit").trim();
    }
    return "";
  });

  if (!clicked) {
    await page.keyboard.press("Enter");
  }
  if (verbose) {
    process.stderr.write(
      `[hapoalim] OTP submitted (clicked='${clicked || "Enter"}'), waiting for portal redirect\n`,
    );
  }
}

function installHapoalimOtpInterceptor(scraper, otpCodeRetriever, verbose) {
  const origGetLoginOptions = scraper.getLoginOptions.bind(scraper);
  scraper.getLoginOptions = (credentials) => {
    const loginOpts = origGetLoginOptions(credentials);
    const successList = loginOpts.possibleResults?.SUCCESS || [];
    return {
      ...loginOpts,
      possibleResults: {
        ...loginOpts.possibleResults,
        SUCCESS: [
          ...successList,
          /\/(portalserver\/HomePage|ng-portals(-bt)?\/rb\/he\/)/i,
        ],
      },
      postAction: async () => {
        const page = scraper.page;
        const initialUrl = page.url();
        const started = Date.now();
        const deadline = started + 240_000;
        let otpSubmitted = false;
        let loggedDomSnapshot = false;

        // Brief settle delay after clicking .login-btn so XHR response / errors render.
        await sleep(1000);

        while (Date.now() < deadline) {
          const currentUrl = await page
            .evaluate(() => window.location.href)
            .catch(() => page.url());
          const leftAuth =
            currentUrl !== initialUrl && !currentUrl.includes("/ng-portals/auth/");
          if (leftAuth) {
            return;
          }

          const { frame, state, summaries } = await findHapoalimOtpTarget(page);
          if (state?.stage === "LOGIN_ERROR") {
            throw new Error(`INVALID_PASSWORD: ${state.errorText}`);
          }

          if (!otpSubmitted && otpCodeRetriever && frame && state?.stage === "OTP") {
            if (verbose) {
              process.stderr.write(
                `[hapoalim] OTP prompt detected: ${JSON.stringify(state.inputMeta)} hint=${state.hint || "none"}\n`,
              );
            }
            const code = await otpCodeRetriever(state.hint || "SMS");
            await submitHapoalimOtp(page, frame, state, code, verbose);
            otpSubmitted = true;
          } else if (!otpSubmitted && verbose && !loggedDomSnapshot && Date.now() - started > 6000) {
            loggedDomSnapshot = true;
            process.stderr.write(
              `[hapoalim] Auth DOM snapshot after 6s: ${JSON.stringify(summaries)}\n`,
            );
            await page
              .screenshot({ path: "/data/hapoalim-auth-debug.png", fullPage: true })
              .catch(() => {});
          }

          await sleep(800);
        }
        throw new Error(`Timed out waiting for Hapoalim login redirect from ${initialUrl}`);
      },
    };
  };
}

function writeJsonAndExit(payload, code) {
  process.stdout.write(`${JSON.stringify(payload)}\n`, () => {
    process.exit(code);
  });
}

async function main() {
  const reader = createLineReader();
  const input = JSON.parse(await reader.nextLine());
  const additionalInfo = Boolean(input.additionalTransactionInformation);
  const requestDelayMs = Number(input.requestDelayMs || 0);
  const verbose = Boolean(input.verbose);

  const options = {
    companyId: input.companyId,
    startDate: new Date(input.startDate),
    combineInstallments: Boolean(input.combineInstallments),
    additionalTransactionInformation: additionalInfo,
    verbose,
    showBrowser: Boolean(input.showBrowser),
    args: buildBrowserArgs(input.userDataDir),
    preparePage: async (page) => {
      await installApiRequestPacer(page, requestDelayMs);
    },
  };
  if (additionalInfo || requestDelayMs > 0) {
    options.defaultTimeout = 90000;
  }
  if (process.env.PUPPETEER_EXECUTABLE_PATH) {
    options.executablePath = process.env.PUPPETEER_EXECUTABLE_PATH;
  }

  const credentials = { ...input.credentials };
  let otpCodeRetriever = null;
  if (input.enableOtp) {
    otpCodeRetriever = async (hint = "") => {
      process.stdout.write(
        `${JSON.stringify({ event: "OTP_REQUIRED", hint: String(hint || "") })}\n`,
      );
      const reply = JSON.parse(await reader.nextLine());
      if (!reply.otp) {
        throw new Error(reply.error || "OTP retrieval aborted");
      }
      return String(reply.otp);
    };
    credentials.otpCodeRetriever = otpCodeRetriever;
    options.otpCodeRetriever = otpCodeRetriever;
  }

  const scraper = createScraper(options);
  if (input.companyId === "hapoalim") {
    installHapoalimOtpInterceptor(scraper, otpCodeRetriever, verbose);
  }
  if (verbose) {
    scraper.onProgress((companyId, payload) => {
      process.stderr.write(`[${companyId}] ${payload.type}\n`);
    });
  }

  const result = await scraper.scrape(credentials);
  reader.close();
  writeJsonAndExit(result, result.success ? 0 : 1);
}

main().catch((err) => {
  writeJsonAndExit(
    {
      success: false,
      errorType: "RUNNER_ERROR",
      errorMessage: err instanceof Error ? err.message : String(err),
    },
    1,
  );
});
