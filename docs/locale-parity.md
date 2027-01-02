# Locale parity: switching language without a page load

`reusable-locale-parity.yml` builds a prerendered site, serves it and, for every page that has a translation, switches language through the picker. It fails if:

- the switch or Back loads a new document,
- the text, title, `lang`, head metadata, links or translated attributes differ from a fresh load of the same URL,
- the browser console reports an error,
- no page declares a translation.

## Requirements on the site

- Each translated page has `<link rel="alternate" hreflang="...">` for itself and for its translations.
- The picker is `flr-site-locale-picker` from `@ferrlabs/ui-ng`: its first button opens an overlay with one `a[hreflang]` per language.
- The `package.json` in `working-directory` declares `packageManager` and installs with pnpm from its lockfile.

## Caller

```yaml
  locale-parity:
    name: Check site language switch
    permissions:
      contents: read
    uses: FerrLabs/.github/.github/workflows/reusable-locale-parity.yml@<sha> # main
    with:
      package: '@ferrfleet/site'
      output-directory: site/dist/analog/public
```

| Input | Default |
|---|---|
| `package` | required |
| `output-directory` | required, relative to the repository root |
| `working-directory` | `.`, where `package.json` and the lockfile are |
| `build-command` | `pnpm --filter <package> build`, run from `working-directory` |
| `runner` | `ferrlabs-k8s` for private repositories, `ubuntu-latest` for public ones |
| `node-version` | `26` |

The site needs no Playwright dependency: the checker brings its own, pinned in `scripts/locale-parity`.
