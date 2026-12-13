# Updating Penguin Mail

`package.nix` repackages the project's pre-built Linux tarball (`penguin-mail-VERSION-x86_64.tar.gz`) from its GitHub release, pinned by `version` and `hash`. Before bumping, work backwards from the new tarball to the GitHub Actions run that built it and to the source commit that run checked out, as below. Every step uses `gh` against the public repository and needs no extra authentication.

## What this check proves, and what it doesn't

It proves that the tarball you download is the file a GitHub Actions run of `.github/workflows/release.yml` produced, that the run checked out the release tag's commit, and that the project's packaging key signed its checksum. You can then read what that run did, at that commit.

It rests on GitHub's own records: the run logs, and the asset's uploader and timestamps. Nothing here can be checked offline against a signature that ties the binary to the source. The project publishes no build attestations (for v1.1.1, the attestations API returned 404 for the tarball's digest).

You cannot rebuild the tarball and compare it either. The release build compiles in the project's Google and Microsoft client values from CI secrets, so no build of the public source matches it byte for byte.

"Nothing extra inside" comes from reading the release workflows and the scripts they call at the tag commit, plus the Cargo dependencies in `Cargo.lock`. Nothing compares the binary's contents with the source.

Redo every step for each version. A pass for one version says nothing about the next.

## 1. Find the release and the tag commit

```sh
version=1.1.1
gh release view "v$version" --repo c9dev/penguin-mail --json tagName,publishedAt,assets --jq '.tagName, .publishedAt, (.assets[].name)'
tag_commit=$(gh api "repos/c9dev/penguin-mail/commits/v$version" --jq .sha)
echo "$tag_commit"
```

For v1.1.1 the tag commit is `71a32dea0454bc0c24c348542d0f322c78555e2a`.

## 2. Verify the signature and the checksum

Keep downloads in a fresh, empty directory, and run nothing from inside it.

```sh
scratch_path=$(mktemp -d)
cd "$scratch_path"
gh release download "v$version" --repo c9dev/penguin-mail -p "penguin-mail-$version-x86_64.tar.gz" -p SHA256SUMS -p SHA256SUMS.asc
gh api "repos/c9dev/penguin-mail/contents/packaging/apt/penguin-mail-archive-keyring.gpg?ref=$tag_commit" --jq .content | base64 -d > keyring.gpg
gpgv --keyring "$scratch_path/keyring.gpg" SHA256SUMS.asc SHA256SUMS
sha256sum --ignore-missing -c SHA256SUMS
```

`gpgv` must report a good signature from key `FE3C3B6E699AF939DC4670DCF3A853035C3E2B8E` ("Penguin Mail packages"). If the fingerprint is different, or the keyring at the tag commit has changed, stop and ask Stan before going on.

`sha256sum` must print `penguin-mail-VERSION-x86_64.tar.gz: OK`.

## 3. Check the asset's metadata

```sh
gh api "repos/c9dev/penguin-mail/releases/tags/v$version" --jq '.published_at, (.assets[] | select(.name|test("x86_64.tar.gz|SHA256SUMS")) | "\(.name) created=\(.created_at) updated=\(.updated_at) uploader=\(.uploader.login) digest=\(.digest)")'
grep "x86_64.tar.gz" SHA256SUMS
gh api "repos/c9dev/penguin-mail/attestations/sha256:$(grep "x86_64.tar.gz" SHA256SUMS | cut -d' ' -f1)"
```

Expect:

- the uploader is `github-actions[bot]` for the tarball, `SHA256SUMS` and `SHA256SUMS.asc`;
- the tarball's `digest` equals its line in `SHA256SUMS`;
- `created` and `updated` are seconds apart, and no later than the release's `published_at`. A later `updated` means the file was replaced after the run.

The attestations call returned 404 for v1.1.1. If it returns an attestation for a later version, verify it with `gh attestation verify penguin-mail-$version-x86_64.tar.gz --repo c9dev/penguin-mail`. That is a stronger check than this document describes, so note it here.

## 4. Find the Release run and match the checksum in its log

```sh
gh run list --repo c9dev/penguin-mail --workflow release.yml --limit 20 --json databaseId,headBranch,headSha,event,conclusion,createdAt,url --jq ".[] | select(.headBranch == \"v$version\")"
run_id=…   # the run with conclusion "success" and headSha == $tag_commit
gh api "repos/c9dev/penguin-mail/actions/runs/$run_id" --jq '"run: \(.name) event=\(.event) actor=\(.actor.login) sha=\(.head_sha) attempt=\(.run_attempt) path=\(.path)"'
gh run view "$run_id" --repo c9dev/penguin-mail --log > "$scratch_path/run.log"
grep -n "$(grep "x86_64.tar.gz" SHA256SUMS | cut -d' ' -f1)" "$scratch_path/run.log"
```

Expect `event=push`, `sha` equal to `$tag_commit`, and `path=.github/workflows/release.yml`. Failed runs for the same tag are normal. So are re-runs: v1.1.1 succeeded on attempt 4, and `gh run view --log` shows the latest attempt.

The tarball's checksum must appear in the "Publish the release / Publish packages" job, where it runs `cat SHA256SUMS`. The log line's timestamp should come a few seconds before the asset's `created_at` (for v1.1.1: 00:35:46 in the log, 00:35:50 for the asset, both UTC).

The release might instead have been published by a separate `workflow_dispatch` run of `.github/workflows/publish-release.yml`, which reuses an earlier Release run's artifacts. In that case, find the checksum in that run's log. Also check its inputs: `tag` must be the tag, `source_sha` the tag commit, and `artifact_run_id` a successful Release run on that same commit.

```sh
gh run list --repo c9dev/penguin-mail --workflow publish-release.yml --limit 5 --json databaseId,headSha,event,conclusion,createdAt,url
```

## 5. Read what the run did

```sh
source_path=$(mktemp -d)
gh api "repos/c9dev/penguin-mail/tarball/$tag_commit" > "$source_path/source.tgz"
tar -xzf "$source_path/source.tgz" -C "$source_path"
```

At the tag commit, read `.github/workflows/release.yml` and `.github/workflows/publish-release.yml`, and the scripts they call: `scripts/ci-deps.sh`, `scripts/stage.sh` and `scripts/package.sh`. Compare them with the previous version's (`gh api "repos/c9dev/penguin-mail/compare/vOLD...v$version"` lists the changed files). Look for:

- new downloads or install steps;
- `uses:` actions that are not pinned to a full commit hash;
- anything that changes `dist/` between the build job's `upload-artifact` and the publish job's `sha256sum`;
- a build no longer done with `cargo build --release -p mailrs -p mailrs-cli` in the pinned `ubuntu:26.04@sha256:…` container.

For dependency changes, read the `Cargo.lock` diff.

## 6. Package-specific rechecks

From the extracted tarball:

```sh
mkdir "$scratch_path/x"
tar -xzf "penguin-mail-$version-x86_64.tar.gz" -C "$scratch_path/x"
cd "$scratch_path/x/penguin-mail-$version-x86_64"
for binary_file in bin/*; do echo "== $binary_file"; readelf -d "$binary_file" | grep NEEDED; done
head -10 README
strings bin/penguin-mail | grep -c 'apps\.googleusercontent\.com'
```

- **Linked libraries.** For 1.1.1, `bin/penguin-mail` needs `libwebkitgtk-6.0.so.4`, `libgtk-4.so.1`, `libpango-1.0.so.0`, `libgdk_pixbuf-2.0.so.0`, `libcairo.so.2`, `libgraphene-1.0.so.0`, `libgio-2.0.so.0`, `libjavascriptcoregtk-6.0.so.1`, `libgobject-2.0.so.0`, `libglib-2.0.so.0`, `libadwaita-1.so.0`, `libgcc_s.so.1`, `libm.so.6`, `libc.so.6` and `ld-linux-x86-64.so.2`. `bin/penguin-mail-cli` needs only `libgcc_s`, `libm`, `libc` and the loader. A new entry needs a matching `buildInputs` addition in `package.nix`.
- **libadwaita minimum.** The README names 1.8 for 1.1.1, and the system has 1.10. Check the system's version with `nix eval --impure --raw --expr '(builtins.getFlake "path:/home/stan/nix-meridian").nixosConfigurations.stan-latitude.pkgs.libadwaita.version'`.
- **Google client.** The `strings` count must be above 0. If it drops to 0, the release no longer carries the project's Google client, and Gmail sign-in would need one of your own.
- **Self-updater.** In the source, `app/src/packaging.rs` and `app/src/update/install.rs` must behave as they do in 1.1.1. The tarball is built with no `packaging-*` feature, so it counts as `Packaging::Native` and updates itself. `method_for` then installs into the prefix two levels above the running binary, which here is the read-only store path, so an install attempt fails and changes nothing. Preferences → "Check for updates" turns off its notices. If a new version installs anywhere else, such as `~/.local` or `~/.config/autostart`, the package needs a way to stop that before the bump.

## 7. Bump

Convert the tarball's line in `SHA256SUMS` to SRI form, then set `version` and `hash` in `package.nix`:

```sh
nix hash convert --hash-algo sha256 --to sri "$(grep "x86_64.tar.gz" "$scratch_path/SHA256SUMS" | cut -d' ' -f1)"
```

Build and check both binaries:

```sh
nix build --print-out-paths 'path:/home/stan/nix-meridian#nixosConfigurations.stan-latitude.pkgs.penguin-mail'
result/bin/penguin-mail --version
result/bin/penguin-mail-cli --version
```

Both must print the new version.
