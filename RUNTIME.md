# Using the PicosecCI runtime

The PicosecCI runtime runs your Cloudflare Workers tests without starting workerd for each test file. Your test files, your Worker code and your wrangler config stay as they are. You change one step in CI and one line in your vitest config. In the pipeline we measured, the server suite went from 635 seconds to 46 seconds with the same tests passing.

The runtime is proprietary. You need an access key, which you get by opening an issue in this repository titled "Runtime access" with your organisation's name and the Workers features your tests use.

## Is it a fit for your tests?

It fits when your tests use vitest with `@cloudflare/vitest-pool-workers`, or an equivalent setup that runs each test file inside workerd, and spend most of their time starting runtimes. Check [TECH.md](TECH.md) for the Workers features the runtime supports. If your tests depend on a feature it lists as missing, keep those tests on workerd.

Keep a workerd run in CI as well. We run every pull request on the PicosecCI runtime and every push to main plus a nightly run on workerd, so any difference between the two shows up within a day.

## What you need

You need four things before you start:

1. The access key, stored as a repository secret, for example `PICOSEC_RUNTIME_KEY`.
2. A pinned runtime version, a full commit id you get with the key. Keep it in a file in your repo, such as `picosec-runtime.version`, so a version change is its own pull request.
3. A Linux x64 runner. A self-hosted runner reuses the runtime's install between runs; a GitHub-hosted runner installs it on every run, which adds a minute or two.
4. vitest 3 or later.

## Step 1: install the runtime in CI

Add the runtime action to the job that runs your Workers tests, before the tests:

```yaml
      - id: rt
        run: echo "version=$(tr -d '[:space:]' < picosec-runtime.version)" >> "$GITHUB_OUTPUT"
      - uses: RayyanZahid/picosecci/actions/runtime@<sha>
        with:
          key: ${{ secrets.PICOSEC_RUNTIME_KEY }}
          version: ${{ steps.rt.outputs.version }}
```

The action exports two environment variables to the rest of the job. `PICOSEC_RUNTIME` is where the runtime is installed. `PICOSEC_RUN` is the command prefix that runs your tests on it. The first run on a runner takes a minute or two; later runs on the same self-hosted runner reuse the install and take a few seconds.

## Step 2: point vitest at the runtime

In the vitest config for your Workers tests, use the runtime's preset when `PICOSEC_RUNTIME` is set and your existing workerd pool otherwise:

```ts
import { defineConfig } from "vitest/config";
import { cloudflareTest } from "@cloudflare/vitest-pool-workers";

const runtime = process.env.PICOSEC_RUNTIME;
const picosec = runtime ? (await import(`${runtime}/integrations/vitest/index.mjs`)).picosecRuntime : null;

export default defineConfig({
  plugins: picosec
    ? [picosec({ wrangler: "./wrangler.jsonc", main: "./src/index.ts" })]
    : [cloudflareTest({ wrangler: { configPath: "./wrangler.jsonc" } })],
});
```

The preset gives each test file a fresh runtime over fresh storage, built from your wrangler config, and provides `cloudflare:workers` and `cloudflare:test` to your tests. Helpers such as `env`, `runInDurableObject` and `runDurableObjectAlarm` keep working.

### When a test needs a feature the runtime lacks

If your wrangler config has a binding the runtime doesn't support yet, such as an R2 bucket, supply your own stand-in through the `bindings` option. Each entry maps a binding name to a function that returns its value, and the preset calls it once per test file, so state never carries over between files:

```ts
picosec({
  wrangler: "./wrangler.jsonc",
  main: "./src/index.ts",
  bindings: {
    UPLOADS: () => new MemoryBucket(), // your own small in-memory R2 stand-in
  },
})
```

A binding you supply replaces whatever the runtime would build for that name. If a binding has no support and no stand-in, setup stops with a message naming it, so you can add a stand-in or keep that suite on workerd. Tell us which stand-ins you write, since that's how we decide what to support next.

## Step 3: run the tests on it

Run the same test command behind the prefix:

```yaml
      - run: $PICOSEC_RUN vitest run
        working-directory: packages/worker
```

Leave the workerd path in place for your push and nightly runs. Without `PICOSEC_RUNTIME` set, your config falls back to the workerd pool.

## Step 4: check it

The first pull request on the runtime should pass the same tests as workerd. Compare the test counts in both runs. Then measure the gain with `scripts/ab.sh` from this repo, running the suite both ways on the same runner. If a test passes on workerd and fails on the runtime, open an issue with the test and the error; don't work around it in your code.

## Updating the runtime

Change the version in `picosec-runtime.version` in its own pull request. The first run on each runner after a version change takes a minute or two again, and the pull request's own CI tells you whether the new version passes your tests.

## Keeping the key safe

The key only reads the runtime. Keep it in a repository secret, and don't make it available to workflows that run for pull requests from forks, since those run code you haven't reviewed. If a key leaks, ask us to revoke it in the same issue thread and we'll issue a new one.
