# Using the PicosecCI runtime

The PicosecCI runtime runs your Cloudflare Workers tests without starting workerd for each test file. Your test files, your Worker code and your wrangler config stay as they are. You change one step in CI and one line in your vitest config. In the pipeline we measured, the server suite went from 635 seconds to 46 seconds with the same tests passing.

The runtime is proprietary and ships as a compiled package. You need an access token, which you get by opening an issue in this repository titled "Runtime access" with your organisation's name and the Workers features your tests use.

## Is it a fit for your tests?

It fits when your tests use vitest with `@cloudflare/vitest-pool-workers`, or an equivalent setup that runs each test file inside workerd, and spend most of their time starting runtimes. Check [TECH.md](TECH.md) for the Workers features the runtime supports. If your tests depend on a feature it lists as missing, keep those tests on workerd.

Keep a workerd run in CI as well. We run every pull request on the PicosecCI runtime and every push to main plus a nightly run on workerd, so any difference between the two shows up within a day.

## What you need

You need four things before you start:

1. The access token, stored as a repository secret named `PICOSEC_RELEASE_TOKEN`. It can only download runtime packages.
2. A runtime version and its package's sha256, both given to you with the token. Keep them in a file in your repo named `picosec-runtime.pin`, as the version and the sha256 on one line separated by a space, so a version change is its own pull request.
3. A Linux x64 runner. A self-hosted runner reuses the runtime's install between runs; a GitHub-hosted runner installs it on every run, which adds a minute or two.
4. vitest 3 or later, and a wrangler config in JSON or JSONC.

## Step 1: install the runtime in CI

Add the runtime action to the job that runs your Workers tests, before the tests:

```yaml
      - id: rt
        run: |
          read -r version sum < picosec-runtime.pin
          echo "version=$version" >> "$GITHUB_OUTPUT"
          echo "sha256=$sum" >> "$GITHUB_OUTPUT"
      - uses: RayyanZahid/picosecci/actions/runtime@<sha>
        with:
          token: ${{ secrets.PICOSEC_RELEASE_TOKEN }}
          version: ${{ steps.rt.outputs.version }}
          sha256: ${{ steps.rt.outputs.sha256 }}
```

The action exports two environment variables to the rest of the job. `PICOSEC_RUNTIME` is where the runtime is installed. `PICOSEC_RUN` is the command prefix that runs your tests on it. The action refuses a package that doesn't match your pinned sha256. The first run on a runner takes about a minute; later runs on the same self-hosted runner reuse the install and take a few seconds.

## Step 2: point vitest at the runtime

In the vitest config for your Workers tests, use the runtime's preset when `PICOSEC_RUNTIME` is set and your existing workerd pool otherwise:

```ts
import { defineConfig } from "vitest/config";
import { cloudflareTest } from "@cloudflare/vitest-pool-workers";

const runtime = process.env.PICOSEC_RUNTIME;
const picosec = runtime ? (await import(`${runtime}/vitest.mjs`)).picosecRuntime : null;

export default defineConfig({
  plugins: picosec
    ? [picosec({ wrangler: "./wrangler.jsonc", main: "./src/index.ts" })]
    : [cloudflareTest({ wrangler: { configPath: "./wrangler.jsonc" } })],
});
```

The preset gives each test file a fresh runtime over fresh storage, built from your wrangler config, and provides `cloudflare:workers` and `cloudflare:test` to your tests. Helpers such as `env`, `SELF`, `runInDurableObject`, `runDurableObjectAlarm`, `createExecutionContext` and `waitOnExecutionContext` keep working. It runs every test file in one process, one file at a time, unless your config already sets `isolate` or `maxWorkers`.

The preset takes these options:

| Option | What it sets |
|---|---|
| `wrangler` | the path of your wrangler config, required |
| `main` | your Worker's entry module, by default the `main` in your wrangler config |
| `vars` | extra variables on top of the config's `vars` |
| `bindings` | your own stand-ins for bindings, described below |
| `stateDir` | where test storage goes, by default a temporary folder |

If a dependency of your Worker imports `cloudflare:workers` itself, add it to `test.server.deps.inline` in your vitest config so it gets the runtime's version.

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

Change the version and sha256 in `picosec-runtime.pin` in its own pull request. The first run on each runner after a version change takes about a minute again, and the pull request's own CI tells you whether the new version passes your tests.

## Keeping the token safe

The token can only download runtime packages. Keep it in a repository secret, and don't make it available to workflows that run for pull requests from forks, since those run code you haven't reviewed. If a token leaks, ask us to revoke it in the same issue thread and we'll issue a new one.
