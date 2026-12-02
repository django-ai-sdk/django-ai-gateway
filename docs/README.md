# Django AI Gateway - Documentation

The documentation site, built with [dokk](https://github.com/terminalkitten/dokk) from the Markdown in `content/`. `dokk.toml` builds it into `public/` at the repository root. A push to `main` that changes `docs/` deploys it to GitHub Pages at `https://django-ai-sdk.github.io/django-ai-gateway/`.

## Local development

```shell
just docs-serve   # http://127.0.0.1:8002/, reloads on save
just docs-build   # link check, then the site into public/
```

## Writing

Pages are Markdown files under `content/`, and `dokk.toml` sets the sidebar. Link to other pages by their file, relative to the current one (`[Settings](reference/settings.md)`). Use dokk's `:::note`, `::::cards` and `::::tabs` blocks for callouts, cards and tabs.

`assets/` holds the README banner, light and dark, as SVG and as PNG at twice the size. `docs/public/` holds the logo and favicon of the docs site.
