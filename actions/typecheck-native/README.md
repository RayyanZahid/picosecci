# typecheck-native

Runs the typecheck with TypeScript's native compiler, which TypeScript 7 ships, and keeps your project's own `tsc` as the reference. The native compiler checks a large project in a second or two where `tsc` takes 15 seconds or more. It's a different program, though, and it can disagree with `tsc`. This action lets `tsc` decide whenever the two could differ.

It has two modes:

- **fast**, for pull requests. The native compiler runs alone, and a clean result passes the step. If it reports any error, the reference command runs and its verdict decides, so a native false alarm never fails a job.
- **parity**, for pushes to the default branch. Both run, and the reference decides. The action compares their diagnostics by file, line, column and error code, prints every difference, and sets the `parity` output. That is where a native miss would show up, an error the native compiler didn't report.

```yaml
- uses: RayyanZahid/picosecci/actions/typecheck-native@<commit-sha>
  with:
    mode: ${{ github.event_name == 'push' && 'parity' || 'fast' }}
    package: typescript@7.1.0-dev.20261201.1
    reference: npx --no-install tsc --noEmit -p tsconfig.json
```

The native compiler is installed once per runner into the tool cache from the exact `package` you pin. npm checks it against the registry's integrity hash. TypeScript 7 publishes it as `typescript@7.x` with the binary `tsc`. The earlier previews were `@typescript/native-preview` with the binary `tsgo`; pass `bin: tsgo` for those.

The reference can be any command that runs your `tsc` with `--noEmit`. The action adds `--pretty false`. Point it at an incremental build-info file if you keep one, such as the one [tsc-incremental](../tsc-incremental/) uses, so the fallback runs warm.

## Prove parity before you rely on it

Run parity mode on your own tree before you switch a pull request workflow to fast mode. Then add a type error in a probe commit and check that both compilers report it.

Parity was exact on the fixture in this repository's selftest, clean and with a probe error. On a real Next.js app it took one version change.

| Native compiler | Clean tree | Probe type error |
|---|---|---|
| `typescript@7.0.2` | 1 extra error (TS1516) | not run |
| `typescript@7.1.0-beta` | 1 extra error (TS1516) | not run |
| `typescript@7.1.0-dev.20261201.1` | same diagnostics | same TS2322, same place |

The extra error was TS1516, "A character class range must not be bounded by another character class". The native compiler reported it on a regular expression whose character class uses literal characters (U+D7FF, U+E000, U+FFFD) with the `u` flag. `tsc` 5.9 accepts that expression, and so does the later native build. In fast mode the false alarm didn't fail anything, because the reference ran and passed. But it made every run pay for both compilers, so pin a version that matches your tree.

## What we measured

On that app, on a 24-CPU self-hosted runner, with `node_modules` already in place, warm:

| | Incremental `tsc` | Native, fast mode |
|---|---|---|
| Typecheck step | 14 to 19 s | 5 to 8 s |
| Typecheck job | 27 to 32 s | 18 to 25 s |

The native compiler itself took 1.3 seconds warm and about 5 seconds on its first run on a runner. Parity mode on the default branch costs both runs, about 17 seconds there. With the probe error in fast mode, the step took both runs and failed on the reference's verdict.

## Limits

- Fast mode can't see a native miss on a pull request. Parity mode on the default branch catches it after the merge, and `tsc` still decides there.
- A dev build is a nightly. Pin the exact version, and move to a stable release once one matches your tree.
- Diagnostics are compared by location and code, not by message text, because the two compilers word some messages differently.
- The native output is printed indented, so a tsc problem matcher (setup-node registers one) annotates only the reference's errors.
