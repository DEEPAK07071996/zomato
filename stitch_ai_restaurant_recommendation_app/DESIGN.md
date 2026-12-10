---
name: Ember & Table
colors:
  surface: '#151311'
  surface-dim: '#151311'
  surface-bright: '#3c3936'
  surface-container-lowest: '#100e0c'
  surface-container-low: '#1e1b19'
  surface-container: '#221f1d'
  surface-container-high: '#2c2927'
  surface-container-highest: '#373432'
  on-surface: '#e8e1dd'
  on-surface-variant: '#e2beb9'
  inverse-surface: '#e8e1dd'
  inverse-on-surface: '#33302d'
  outline: '#a98984'
  outline-variant: '#5a413d'
  surface-tint: '#ffb4a8'
  primary: '#ffb4a8'
  on-primary: '#690001'
  primary-container: '#f95b49'
  on-primary-container: '#5c0000'
  inverse-primary: '#b3291d'
  secondary: '#ffb4a8'
  on-secondary: '#5c1911'
  secondary-container: '#7c3127'
  on-secondary-container: '#ff9f91'
  tertiary: '#6ed4ee'
  on-tertiary: '#003640'
  tertiary-container: '#2b9db6'
  on-tertiary-container: '#002e38'
  error: '#ffb4ab'
  on-error: '#690005'
  error-container: '#93000a'
  on-error-container: '#ffdad6'
  primary-fixed: '#ffdad5'
  primary-fixed-dim: '#ffb4a8'
  on-primary-fixed: '#410000'
  on-primary-fixed-variant: '#900c07'
  secondary-fixed: '#ffdad5'
  secondary-fixed-dim: '#ffb4a8'
  on-secondary-fixed: '#3e0402'
  on-secondary-fixed-variant: '#792f25'
  tertiary-fixed: '#acedff'
  tertiary-fixed-dim: '#6ed4ee'
  on-tertiary-fixed: '#001f26'
  on-tertiary-fixed-variant: '#004e5c'
  background: '#151311'
  on-background: '#e8e1dd'
  surface-variant: '#373432'
typography:
  display-lg:
    fontFamily: EB Garamond
    fontSize: 48px
    fontWeight: '500'
    lineHeight: 54px
    letterSpacing: -0.02em
  display-lg-mobile:
    fontFamily: EB Garamond
    fontSize: 36px
    fontWeight: '500'
    lineHeight: 42px
    letterSpacing: -0.015em
  headline-lg:
    fontFamily: EB Garamond
    fontSize: 36px
    fontWeight: '500'
    lineHeight: 42px
    letterSpacing: -0.01em
  headline-lg-mobile:
    fontFamily: EB Garamond
    fontSize: 28px
    fontWeight: '500'
    lineHeight: 34px
    letterSpacing: -0.01em
  headline-md:
    fontFamily: EB Garamond
    fontSize: 28px
    fontWeight: '500'
    lineHeight: 34px
    letterSpacing: -0.005em
  headline-sm:
    fontFamily: EB Garamond
    fontSize: 22px
    fontWeight: '500'
    lineHeight: 28px
  title-md:
    fontFamily: DM Sans
    fontSize: 18px
    fontWeight: '500'
    lineHeight: 24px
  body-lg:
    fontFamily: DM Sans
    fontSize: 16px
    fontWeight: '400'
    lineHeight: 24px
  body-md:
    fontFamily: DM Sans
    fontSize: 14px
    fontWeight: '400'
    lineHeight: 20px
  label-lg:
    fontFamily: DM Sans
    fontSize: 14px
    fontWeight: '500'
    lineHeight: 20px
    letterSpacing: 0.01em
  label-sm:
    fontFamily: DM Sans
    fontSize: 12px
    fontWeight: '500'
    lineHeight: 16px
    letterSpacing: 0.04em
  eyebrow:
    fontFamily: DM Sans
    fontSize: 11px
    fontWeight: '600'
    lineHeight: 14px
    letterSpacing: 0.1em
rounded:
  sm: 0.5rem
  DEFAULT: 1rem
  md: 1.5rem
  lg: 2rem
  xl: 3rem
  full: 9999px
spacing:
  gutter: 1.5rem
  margin: 1.5rem
  space-xs: 0.25rem
  space-sm: 0.5rem
  space-md: 1rem
  space-lg: 1.5rem
  space-xl: 2.5rem
---

## Brand & Style

This design system establishes a warm, editorial dark-mode aesthetic tailored for culinary discovery and restaurant curation. It evokes the atmosphere of an intimate, candlelit dining room—unhurried, tactile, and discerning.

The visual language blends **Editorial Minimalism** with **Tonal Warmth**. Generous negative space and restrained, classical serif typography let food photography and curated descriptions take center stage, while understated geometric sans-serif controls keep navigation effortless. Cool grays and sterile whites are strictly avoided; every surface, border, and shadow carries a subtle warm undertone.

## Colors

The palette is anchored in deep, warm-tinted neutrals that eliminate the harshness of pure black and cool gray:

- **Canvas & Surfaces:** The page background is a near-black charcoal with a faint warm tint (`#0e0c0a`). Elevated surfaces—such as restaurant cards, editorial modules, and forms—step up to layered warm dark browns (`#1a1613`), with input fields sitting slightly lighter to invite interaction.
- **Borders:** Hairline dividers and card outlines use a soft, low-opacity brown-gray to define structure without visual clutter.
- **Typography:** Primary text is a warm off-white (`#f4efe8`) for comfortable reading in low-light environments. Secondary metadata, captions, and inactive labels use a muted taupe—never cool blue-gray.
- **Accent:** Ember red (`#e24b3a`) is reserved sparingly for high-intent focal points: section eyebrows, primary pill-shaped submit buttons, selected budget cards, rating pills, and destination indicator lines. Text and icons placed on ember red surfaces use warm cream (`#f4efe8`) for crisp, accessible contrast.

## Typography

The typographic hierarchy pairs the classical, literary grace of **EB Garamond** with the clean, geometric neutrality of **DM Sans**.

- **Headlines & Restaurant Names:** `EB Garamond` is used for page titles, section headings, and restaurant names, lending an authoritative culinary-magazine voice.
- **UI & Body Copy:** `DM Sans` handles all body copy, form labels, metadata, and interactive controls, ensuring crisp legibility at small sizes.
- **Eyebrows:** Uppercase `DM Sans` (`eyebrow`) in ember red (`#e24b3a`) introduces major sections and featured collections.
- **Responsive Scaling:** Display and large headline roles step down on mobile viewports (`display-lg-mobile`, `headline-lg-mobile`) to preserve balanced line lengths without crowding the screen.

## Layout & Spacing

This design system uses a **fluid 12-column grid** on desktop viewports, adapting to **8 columns** on tablet and **4 columns** on mobile. Content breathes within generous outer margins (`1.5rem` on mobile, expanding up to `3rem` on wide desktop screens) with consistent `1.5rem` column gutters.

- **Rhythm:** Vertical spacing follows a relaxed editorial cadence. Related metadata and form elements use `space-xs` (`0.25rem`) and `space-sm` (`0.5rem`), card interiors use `space-md` (`1rem`) to `space-lg` (`1.5rem`), and distinct editorial sections are separated by `space-xl` (`2.5rem`) or greater.
- **Reflow:** Multi-column restaurant grids collapse cleanly to 2-column layouts on tablet and single-column stacks on mobile, maintaining full-bleed imagery and comfortable tap targets.

## Elevation & Depth

Depth is conveyed through **tonal layering** reinforced by **soft, low-contrast ambient shadows** and **hairline brown-gray borders**.

- **Tonal Layers:** Moving from the `#0e0c0a` canvas to `#1a1613` cards and slightly lighter dark brown inputs creates a natural, tactile hierarchy without relying on heavy drop shadows.
- **Ambient Shadows:** Elevated cards and floating panels use wide, diffused shadows tinted with warm near-black at low opacity, grounding them gently against the dark background.
- **Hairline Borders:** Subtle 1px borders in muted brown-gray define card edges and input boundaries, ensuring crisp separation even on OLED displays.

## Shapes

The shape language is **generously rounded and pill-forward** (`roundedness: 3`), softening the dark editorial palette and making interactive elements feel approachable.

- **Cards & Containers:** Restaurant cards, editorial modules, and budget selection cards feature large `18px` (`1.125rem`) to `24px` (`1.5rem`) corner radii.
- **Buttons & Pills:** Primary submit buttons, filter chips, and rating badges use full pill-shaped radii (`9999px`).
- **Inputs:** Form fields use a softer `12px`–`16px` radius to distinguish them from pill buttons while remaining cohesive with surrounding cards.

## Components

- **Buttons:** Primary actions are pill-shaped (`9999px`) with an ember red (`#e24b3a`) fill and warm cream (`#f4efe8`) `label-lg` text. Secondary actions use a transparent or `#1a1613` fill with a hairline brown-gray border and warm off-white text.
- **Chips & Rating Pills:** Filter chips sit on `#1a1613` surfaces with hairline borders, shifting to ember red (`#e24b3a`) when active. Rating pills use compact pill geometry with ember red accents to highlight curated scores.
- **Cards:** Restaurant and editorial cards use `#1a1613` backgrounds, `18px` rounded corners, hairline brown-gray borders, and soft ambient shadows. Restaurant names are set in `EB Garamond` (`headline-sm`), paired with muted taupe metadata in `DM Sans`.
- **Budget Cards:** Selectable budget tiers use `18px` rounded cards. Unselected states rest on `#1a1613` with a hairline border; selected states highlight with an ember red (`#e24b3a`) border or fill accent.
- **Input Fields:** Text inputs and search bars use a slightly lighter warm dark brown surface than cards, `12px`–`16px` rounded corners, hairline brown-gray borders, and muted taupe placeholders. Focus states transition the border to warm off-white or ember red.
- **Checkboxes & Radio Buttons:** Minimalist controls with hairline brown-gray borders on `#1a1613` surfaces, filling with ember red (`#e24b3a`) and a warm cream indicator when selected.
- **Lists & Destination Lines:** Curated restaurant lists separate items with subtle hairline brown-gray dividers. Destination and route indicators use thin ember red (`#e24b3a`) accent lines to guide the eye between stops.