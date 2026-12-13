---
name: react-router-design-system
description: "MUI design system mechanics for a React Router app: one `createTheme`, typed palette roles, `styleOverrides`, `sx`, responsive layout, and the table, form, dialog and status patterns. Load when styling a component, adding a token, or finding an inline colour or pixel value."
applyTo: '{{ template.react_router_path | default("advisor-dashboard") }}/app/**/*.tsx,{{ template.react_router_path | default("advisor-dashboard") }}/app/**/*theme*.ts,{{ template.react_router_path | default("advisor-dashboard") }}/app/theme/**'
tags: [react-router, web, standards]
---

# Design System in a React Router + MUI App

{{ skill_link("ui-design-system") }} holds the token taxonomy and the rules that refuse raw
colours, pixel spacing and raw font sizes. This skill says what each token becomes in MUI and
Emotion, and how a screen is built from them. A product's own choices, such as which roles
exist and how dense a table is, live in that product's design skill or book.

## Where a value goes

The design system is **one `createTheme(...)` object**, handed to a single `<ThemeProvider>`
at the document root with one `<CssBaseline />` under it. Components read it through `sx`,
`styled` and `useTheme()`.

| Value | Theme key | At the call site |
| --- | --- | --- |
| Colour | `palette` | `color: "text.secondary"`, `borderColor: "divider"` |
| Type | `typography` variants | `variant="body2"` or `typography: "body2"` |
| Space | `spacing`, 8px a step | `p: 2`, `gap: 1.5`, `py: 1.25` |
| Radius | `shape.borderRadius` | `borderRadius: 1` |
| Elevation | `shadows` | `boxShadow: 3` |
| Recurring look | `components.MuiX` | nothing: the component inherits it |

Keep the values in a file that imports nothing from MUI, such as `app/theme/tokens.ts`. The
contrast test, a PDF or a canvas can then read them without building a theme.

**A missing token is added to the theme, then used.** A value that only one embedded widget
needs is a waiver in `.agent-checks.toml`, with its reason.

## Custom palette roles

A role MUI does not ship, such as a sunken surface, is a typed custom palette key. Name it by
the part it plays. A group named after one feature is wrong the day a second screen needs it.

```ts
// app/theme/augmentation.d.ts
import "@mui/material/styles";
declare module "@mui/material/styles" {
  interface Palette {
    surface: { sunken: string };
    border: { subtle: string; control: string };
  }
  interface PaletteOptions {
    surface?: Palette["surface"];
    border?: Palette["border"];
  }
}
```

Every custom key is declared there. An undeclared one is untyped in `sx`, so a typo paints
nothing and no check reports it. Typography variants and component variants augment the same way.

A status colour needs more than `main`. Text on a tinted banner reads a darker ink than a
filled button, so give each status a `soft` surface, an `ink` text and a `line` border.

## Recurring looks: `styleOverrides`

The second time you paste the same `sx`, move it to `theme.components.MuiX`, as
`defaultProps` or `styleOverrides`. A local `sx` that restates what the theme already sets
wins over the theme, so delete it when the theme takes over.

Set the focus mark there too. `MuiButtonBase` takes `&.Mui-focusVisible`, `MuiInputBase`
takes `&.Mui-focused`, and `MuiCssBaseline` takes `a:focus-visible`. A borderless `InputBase`
or a standard `Select` shows no outline of its own.

## Layout

- Start at phone width. `sx` breakpoint objects (`{ xs, sm, md }`) and `Stack` or `Grid` with a
  responsive `direction` drive the change. A fixed width goes with a `maxWidth: "100%"`.
- Wrap route content in a `Container` with a `maxWidth`, so it reads as a centred column.
- Centre a sign-in, empty or error page vertically with a `minHeight: "100dvh"` flex wrapper.
- Leave room for translated strings: let a label wrap before you shorten it.

## Patterns

**Table.** Use `Table` inside a `TableContainer`, which scrolls sideways so the page does not.
Right-align numbers and their headers. Put units in the header. Set density once, with
`MuiTable.defaultProps.size`. A row's actions sit in the last column, each with a name that
includes the row.

**Form.** Use `TextField`, which ties the label, the help text and the error to the input. One
column, related fields under a heading. Show an error in `helperText` with `error`, and move
focus to the first invalid field on submit. One contained button per form.

**Dialog.** Use a dialog when the person must answer before going on: a destructive action, or a
choice of one or two fields. Anything longer is a route. Tie the title with `aria-labelledby`,
name the button with the verb of the title, and let Escape cancel.

**Status.** Use `Alert` with a `severity`, beside what it is about. `success`, `info` and
`warning` keep `role="status"`. An error that stops the person takes `role="alert"`. A loading
region keeps the size of what it replaces. `Chip` shows the state of one row, with its word.

## Wiring

- **SSR.** Emotion styles must reach `<head>` through a shared cache, or hydration drops them.
  See {{ skill_link("react-router-ssr") }}.
- **Dark mode.** Define both colour schemes in the theme. Components read roles and never branch
  on the mode.

## Done

- The commit rules of {{ skill_link("ui-design-system") }} pass with no new waiver.
- A test computes the contrast of every text and background pair of the theme.
- The screen has no sideways scroll at 390px, and Tab shows a mark on every control.
