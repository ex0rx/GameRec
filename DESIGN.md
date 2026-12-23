---
name: GameRec
description: Artwork-led game discovery and recommendations
colors:
  accent: "#BDEB77"
  accent-hover: "#D0F49B"
  on-accent: "#17200D"
  canvas: "#101211"
  canvas-accent: "#29382A"
  surface: "#191C1A"
  elevated: "#222823"
  line: "#2B302C"
  control-line: "#758176"
  ink: "#EDEFE9"
  muted: "#A4ACA1"
  danger: "#F2B8B8"
  rank-gold: "#E7CA82"
  rank-silver: "#CAD4DE"
  rank-bronze: "#DAAC8B"
typography:
  heading:
    fontFamily: "Newsreader, Georgia, Times New Roman, serif"
    fontWeight: 500
  body:
    fontFamily: "Inter Variable, Inter, system-ui, sans-serif"
    fontSize: "1rem"
  label:
    fontFamily: "Inter Variable, Inter, system-ui, sans-serif"
    fontSize: "0.875rem"
rounded:
  control: "8px"
  card: "12px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
  xxl: "32px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    height: "44px"
    padding: "10px 16px"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    height: "44px"
    padding: "10px 16px"
  search-input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.card}"
  game-cover:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.card}"
---

# Design System: GameRec

## Overview

GameRec treats Steam artwork as the visual focus. The surrounding interface uses a dark olive gradient, editorial headings, and quiet dividers. Home and Discover bring the natural-language search action into the first viewport. Artwork, title, context, and actions follow a consistent reading order.

## Colors

An olive gradient carries through the top navigation and fades into the main canvas. Surface and elevated tones give the sidebar, inputs, selected choices, and drawers enough separation. Lime identifies primary actions, current navigation, saved cards, and focus. Use the stronger control border for input and button outlines. Use danger for validation and error feedback.

## Typography

Newsreader gives page and section headings their editorial character. Inter is used for navigation, game titles and details, controls, and prose. Card titles and body text use 16 px, with 14 px for secondary information and card actions. Library counts and recorded playtime use tabular numerals.

Newsreader uses the Latin web subset served by Google Fonts and the upstream SIL Open Font License. [Font source and license](https://github.com/google/fonts/tree/main/ofl/newsreader)

## Layout

The desktop rail collapses into top navigation at 900px. Content shares a maximum width of 1440px and gutters of 20–48px. Game grids move from three columns on desktop to two at 1200px and one at 560px, with a fourth added at 1680px. Library and saved games use rows with shared artwork geometry. Details pair a larger cover with a title and actions, then move below the cover on narrow screens.

## Elevation & Depth

Tonal layers and dividers carry the layout. A dropdown shadow separates title suggestions from the content underneath. The explanation drawer uses a dark scrim and a brief slide-in. Reduced motion disables transitions and animation.

## Shapes

Controls use 8px corners and larger artwork or panels use 12px corners. Catalogue covers and their fallbacks share the Steam 460:215 aspect ratio.

## Components

- **Search.** The global field looks up titles. The page form describes what to play and gives filters their own expandable panel. Lime marks the main submit action and keyboard focus.
- **Game cards.** Artwork and title open details. The first three recommendations have numbered gold, silver, and bronze ribbon medals in the top-right corner of their artwork. Steam and Why this game? use adjacent rows, with a 24 px bookmark in its own 44 px target.
- **Buttons.** Primary actions use lime. Secondary actions use a stronger outline, a dark fill, and a visible hover. Standard buttons have a 44px minimum height.
- **Navigation.** Each destination uses a label and an icon. The current item uses accent text over a tinted surface.
- **Feedback.** Skeletons follow the content grid. Empty and error states use a short explanation and a recovery action when available.
- **Explanations.** Drawers keep the game artwork and title above readable prose, matching features, and any related games supplied by the feature.

## Do's and Don'ts

- **Do** keep critical actions visible with their existing labels.
- **Do** use stored facts and preserve the artwork fallback.
- **Don't** add ornamental badges or unsupported match scores.
- **Don't** use accent fills for inactive navigation.
