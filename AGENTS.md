# Agent Library

## Workstation tooling with mise

- Use `mise` to install and activate runtimes and CLI tools when setting up a
  workstation.
- Copy `templates/mise.toml` to `~/.config/mise/config.toml` with `cp -n` and
  run `mise install` to provision the baseline global tools.
- Run `mise install` when a project has a `mise.toml`. Add a missing tool with
  `mise use <tool>@<version>` for a project or `mise use -g <tool>@<version>`
  for the workstation.
- Stack scaffolds under `scaffolds/*.yml` seed per-project `mise.toml` files.
- Read [README.md](README.md) for the full new-machine setup sequence.
