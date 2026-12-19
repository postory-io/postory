/**
 * The composer settings panel: a SettingsPanel (popover
 * from md, bottom sheet below) of SettingsSections, each one full-width segmented
 * track — SegmentGroup (single), MultiSegmentGroup (toggles) or RatioTiles.
 */
export { SettingsPanel, type SettingsPanelProps } from "./SettingsPanel";
export { SettingsSection, type SettingsSectionProps } from "./SettingsSection";
export {
  SegmentGroup,
  MultiSegmentGroup,
  type SegmentOption,
  type SegmentColumns,
  type SegmentGroupProps,
  type MultiSegmentGroupProps,
} from "./SegmentGroup";
export { RatioTiles, RatioShape, type RatioOption, type RatioTilesProps } from "./RatioTiles";
