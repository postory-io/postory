/**
 * The AI Video Generator hero's three films: each made in Postory, with its exact prompt.
 * Files: `public/videos/video-hero/<key>-loop.mp4` (the silent background, 16:9, its subject on the
 * right), `<key>.mp4` (the film with sound) and `<key>-poster.webp` (its first frame). A changed file takes a new `v`.
 */
export interface HeroClip {
  key: string;
  /** A photo has no playback sources, even when it shares a subject with a film. */
  image?: string;
  title: string;
  prompt: string;
  /** The phone crop's horizontal centre. */
  focus: string;
  /** How dark the film is behind the copy (0–1): less where its left side is dark already. */
  shade: number;
}

const V = "3";
const file = (name: string) => `/videos/video-hero/${name}?v=${V}`;
export function clipFiles({ key, image }: HeroClip) {
  if (image) return { poster: image };
  return {
    loop: file(`${key}-loop.mp4`),
    film: file(`${key}.mp4`),
    poster: `/videos/video-hero/${key}-poster.webp`,
  };
}

export const VIDEO_CLIPS = [
  {
    key: "stride",
    title: "Power of AI video",
    prompt:
      "Turn the photo into a six-second cinematic sports spot. Track alongside this runner in slow motion. Her braids and lime jacket ripple in the wind as the forest streaks by. Gradually widen the shot to show her full stride on the sunlit trail. Keep her profile sharp and her movement natural. One continuous take with a low pulsing beat and soft footfalls. No titles or logos.",
    focus: "92%",
    shade: 0.36,
  },
  {
    key: "ugc",
    title: "UGC ad",
    prompt: "A UGC lip gloss ad filmed on a phone at night with the flash on. The woman from the photo stays close to the lens the whole time and talks to it like to her best friend, quick, dry and amused. She tilts her head, glances at the cherry red tube, gives it a tiny shake beside her cheek and says: {Okay, fries, two coffees, one very long kiss.} She presses her lips together with a soft pop, raises an eyebrow and says: {Still on.} A breath of wind moves the red fur and loose strands of hair, the flash slides over her glossy lips and silver hoops. Then she settles back into exactly the pose of the photo. Slight handheld sway, one continuous take, her face stays on the right of the frame and the left side stays black. Quiet night street. No music, no captions, no text.",
    focus: "74%",
    shade: 0.4,
  },
  {
    key: "vlog",
    title: "Travel vlog",
    prompt: "A travel vlog selfie beside an erupting volcano at night. The man from the photo holds the camera at arm's length and shouts over the roar, thrilled and laughing: {Day four, and that just woke up behind me!} He glances back over his shoulder at the lava fountain, turns to the lens again with wide eyes and says: {Are you seeing this?} Behind him the lava surges higher and bursts, embers stream past the camera, smoke rolls and glows, hot wind whips his curls and jacket. Then he settles back into exactly the pose of the photo. Natural arm's-length handheld shake, one continuous take, his face stays on the right of the frame and the far left stays dark. Deep volcanic roar and crackling embers. No music, no captions, no text.",
    focus: "78%",
    shade: 0.26,
  },
] as const satisfies readonly HeroClip[];

/** Original GPT Image photos, independent of the video generator's films. */
export const IMAGE_CLIPS = [
  {
    key: "alpine",
    title: "Alpine fashion",
    image: "/images/landing/alpine.webp",
    focus: "80%",
    shade: 0.39,
    prompt: "A single high-resolution 16:9 horizontal fashion photograph, a winter sports campaign on a glacier at blue hour. Extreme close three-quarter portrait of an adult East Asian woman, head turned slightly toward the left, chin tilted up, in a sculptural oversized vermilion red quilted expedition jacket with an enormous high collar. A sleek single wraparound mirrored ski visor reflects a miniature razor-sharp panorama of snowy peaks and a sliver of molten orange sunrise in electric cyan glass. Short black hair with a few windswept strands, frost on the hair and jacket, real textured warm skin, serene confident expression, bare lips, nose and cheekbone carved by hard golden sidelight. A few backlit grains of snow suspended in the air. High-end medium-format photography, rich true blacks, crisp fabric seams and optical reflections. Bold asymmetric composition: the model fills the RIGHT half, visor centered 76% across the frame and 38% down, entire face in frame. The entire LEFT half is quiet, deeply shadowed, out-of-focus midnight navy mountains. Keep the top and bottom edges dark. One continuous photograph, no typography, logos, branding, borders or graphics.",
  },
  {
    key: "citrus",
    title: "Fragrance ad",
    image: "/images/landing/citrus.webp",
    focus: "82%",
    shade: 0.55,
    prompt: "Create one photorealistic wide 16:9 luxury perfume campaign photograph. An unlabelled sculptural bottle of luminous honey-amber perfume with thick squared bevelled glass, short gold neck and smooth polished black cylindrical cap is suspended at a slight diagonal just above a black mirror pool. A spectacular translucent ribbon of real water curls around the bottle like a breaking wave, frozen at 1/20000 second in hundreds of razor-sharp droplets. A single curling strip of vivid orange zest twists through the splash. Hot golden backlight shines through the liquid, prismatic caustics on the edges, a crisp white vertical softbox reflection across the glass. Exquisite tactile macro detail, black and burnt orange, high contrast, physically real studio photography, clean art direction. Bottle fully visible at x=74%, y=47% occupying about 60% of the frame height. Concentrate the entire splash, peel and reflections on the RIGHT half. LEFT half is deep velvety near-black negative space with only the faintest warm haze. No horizon line, no text, no writing, no label, no logo, no people, no graphics.",
  },
  {
    key: "blue-depths",
    title: "Ocean wildlife",
    image: "/images/landing/blue-depths.webp",
    focus: "88%",
    shade: 0.56,
    prompt: "A single majestic, photorealistic underwater wildlife photograph in a wide 16:9 landscape frame. A huge humpback whale calf suspended just below the ocean surface, seen up close from slightly below in three-quarter view. The blunt, beautifully textured knobby head and pleated chin catch shimmering pale turquoise caustics. One long white pectoral fin sweeps diagonally down and right. Its body recedes toward the right edge into rich ultramarine. A small adult freediver in a full black wetsuit and long fins floats horizontally at a respectful distance above the whale, silhouetted against the brilliant sunbeams that pierce the rippled surface on the upper RIGHT. Astonishing sense of scale, tranquil, clear water with a little suspended silver plankton, cinematic shafts of natural light, true underwater wide-angle photography. Asymmetric composition: the whale faces left but its entire head stays on the RIGHT side, nose at 57% across, eye at 75% across and 43% down. Keep the entire LEFT half of the frame open, empty, unlit deep midnight blue ocean fading to near-black. No coral, no seabed, no boats, no typography, no watermark, no frame.",
  },
] as const satisfies readonly (HeroClip & { image: string })[];
