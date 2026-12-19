import type { MessageDescriptor } from "react-intl";

/**
 * A network an example post can be drawn for. A post shows only to a user whose
 * network catalog (`GET /api/networks`, the "Write for" picker's) lists its network:
 * TikTok is in preview (back/app/services/networks/registry.py, admins and app
 * reviewers) and shows to everyone the day it is released; Instagram and Facebook
 * show to everyone since Meta's App Review.
 */
export type GalleryPlatform = "x" | "threads" | "bluesky" | "linkedin" | "instagram" | "facebook" | "tiktok";

export const GALLERY_PLATFORMS: readonly GalleryPlatform[] = ["x", "threads", "bluesky", "linkedin", "instagram", "facebook", "tiktok"];

/** The networks' own names, never translated. */
export const PLATFORM_LABEL: Record<GalleryPlatform, string> = {
  x: "X",
  threads: "Threads",
  bluesky: "Bluesky",
  linkedin: "LinkedIn",
  instagram: "Instagram",
  facebook: "Facebook",
  tiktok: "TikTok",
};

/** The gallery's tabs split by the kind of task, never by network. */
export type GalleryCategory = "agent" | "text" | "media";

/** Where a post came from: the chip on its card. `photo`, `clip`: the user's own photo or video ("Use this prompt" opens the picker). */
export type GallerySource = "topic" | "video" | "draft" | "notes" | "link" | "image" | "photo" | "clip";

interface Picture {
  src: string;
  width: number;
  height: number;
}

export interface GalleryPost {
  id: string;
  platform: GalleryPlatform;
  category: Exclude<GalleryCategory, "agent">;
  source: GallerySource;
  /** What the agent made: a post, the first post of a thread, or a post from a link. */
  kind: "post" | "thread" | "link";
  /**
   * An invented creator: no real person or brand. `avatar`: its picture (generated
   * with Nano Banana, `public/images/app/showcase/avatars/`); without one, initials
   * on `hue`. `brand`: a business page (LinkedIn draws its logo square).
   * `headline`: the line under a LinkedIn name.
   */
  author: { name: string; handle: string; hue: number; avatar?: string; brand?: boolean; headline?: MessageDescriptor };
  text: MessageDescriptor;
  /** What was typed to get it; "Use this prompt" hands it to the composer. */
  prompt: MessageDescriptor;
  /** The part of the prompt the user makes their own, selected as it lands: its link, or these words. */
  select?: "link" | MessageDescriptor;
  image?: Picture;
  /**
   * A carousel: the slides the agent drew, in order (4:5; X 16:9) — Instagram swipes one at a
   * time with its counter and dots, Threads scrolls a row, X shows four as a 2×2 grid.
   */
  slides?: Picture[];
  /** A thread from a YouTube video: the video's frame and length on its source chip. */
  video?: { thumb: Picture; length: string };
  /** A thread's first part ("1/4"). */
  part?: string;
  link?: { domain: string; title: MessageDescriptor };
  /** `reposts` is Facebook's shares; `shares` and `saves` are TikTok's rail. */
  stats: { replies: number; reposts?: number; likes: number; views?: number; shares?: number; saves?: number };
  ageHours: number;
  /** TikTok: the sound under the caption; absent, "original sound - <handle>". */
  sound?: string;
}

/**
 * Before the network catalog loads, the networks every user has (round 2's gallery):
 * a preview network's posts wait for the catalog to name it.
 */
export const OPEN_BEFORE_CATALOG: ReadonlySet<GalleryPlatform> = new Set(["x", "threads", "bluesky", "linkedin"]);

/**
 * "Made with Postory": example posts as each network shows them, and the
 * prompt that made each — what the agent does for that network: text posts,
 * threads, an AI image for a post, a post from a link (a full https:// link,
 * selected on insert for the user's own), a caption for the user's own photo or
 * video (`photo`, `clip`: "Use this prompt" opens the picker with it; the clip
 * is the user's own — the agent makes videos too, the Showcase's real ones are on
 * the site), a carousel of AI slides (`slides`; the real output).
 * No two of one network stand next to each other, among every network or only
 * some (each preview network's post stands between two of the open ones).
 * The carousels open the list: the gallery's first row (`Gallery` lays the list out row by row).
 * The pictures were generated for this page with Nano Banana; the slides by the agent.
 */
export const GALLERY_POSTS: readonly GalleryPost[] = [
  {
    id: "g29",
    platform: "threads",
    kind: "post",
    category: "media",
    source: "topic",
    author: { name: "Theo Lindqvist", handle: "theo.remote", hue: 160, avatar: "/images/app/showcase/avatars/theo-lindqvist.webp" },
    text: { id: "start.gallery.g29.text", defaultMessage: "A calmer work-from-home morning starts before you open your inbox. Swipe for four simple steps, then save the routine for tomorrow." },
    prompt: { id: "start.gallery.g29.prompt", defaultMessage: "Make a 4-slide Threads carousel: a 4-step morning routine for people who work from home" },
    slides: [
      { src: "/images/app/showcase/carousel-morning/s1.webp", width: 640, height: 795 },
      { src: "/images/app/showcase/carousel-morning/s2.webp", width: 640, height: 795 },
      { src: "/images/app/showcase/carousel-morning/s3.webp", width: 640, height: 795 },
      { src: "/images/app/showcase/carousel-morning/s4.webp", width: 640, height: 795 },
    ],
    stats: { replies: 58, reposts: 74, likes: 1290 },
    ageHours: 4,
  },
  {
    id: "g28",
    platform: "instagram",
    kind: "post",
    category: "media",
    source: "topic",
    author: { name: "Elsie Moreau", handle: "elsie.bakes", hue: 30, avatar: "/images/app/showcase/avatars/elsie-moreau.webp" },
    text: { id: "start.gallery.g28.text", defaultMessage: "A flat loaf is often a process problem, not a bad recipe.\nSwipe through five common mistakes and what to change. Save this for your next bake.\n#Sourdough #SourdoughBaking #BreadBaking #BakingTips" },
    prompt: { id: "start.gallery.g28.prompt", defaultMessage: "Make a 5-slide Instagram carousel: 5 mistakes that keep your sourdough flat" },
    slides: [
      { src: "/images/app/showcase/carousel-sourdough/s1.webp", width: 640, height: 795 },
      { src: "/images/app/showcase/carousel-sourdough/s2.webp", width: 640, height: 795 },
      { src: "/images/app/showcase/carousel-sourdough/s3.webp", width: 640, height: 795 },
      { src: "/images/app/showcase/carousel-sourdough/s4.webp", width: 640, height: 795 },
      { src: "/images/app/showcase/carousel-sourdough/s5.webp", width: 640, height: 795 },
    ],
    stats: { replies: 312, likes: 11840 },
    ageHours: 6,
  },
  {
    id: "g30",
    platform: "x",
    kind: "post",
    category: "media",
    source: "topic",
    author: { name: "Rosa Mendes", handle: "rosagrows", hue: 120, avatar: "/images/app/showcase/avatars/rosa-mendes.webp" },
    text: { id: "start.gallery.g30.text", defaultMessage: "Drooping, stretching, and pale leaves can all point to one problem: too little light. Check these signs, then save the carousel for your next plant check." },
    prompt: { id: "start.gallery.g30.prompt", defaultMessage: "Make an X post with 4 slides: 4 signs your houseplant needs more light" },
    slides: [
      { src: "/images/app/showcase/carousel-plant-grid/s1.webp", width: 640, height: 358 },
      { src: "/images/app/showcase/carousel-plant-grid/s2.webp", width: 640, height: 358 },
      { src: "/images/app/showcase/carousel-plant-grid/s3.webp", width: 640, height: 358 },
      { src: "/images/app/showcase/carousel-plant-grid/s4.webp", width: 640, height: 358 },
    ],
    stats: { replies: 46, reposts: 210, likes: 1870, views: 47000 },
    ageHours: 10,
  },
  {
    id: "g19",
    platform: "instagram",
    kind: "post",
    category: "media",
    source: "photo",
    author: { name: "Giulia Romano", handle: "giulia.cooks", hue: 12, avatar: "/images/app/showcase/avatars/giulia-romano.webp" },
    text: { id: "start.gallery.g19.text", defaultMessage: "Sunday is pappardelle day 🍝 Hand-cut ribbons, a ragù that simmered for four hours, and nobody talks for the first ten minutes. Recipe in my bio — save it for a slow weekend. #homemadepasta #sundaydinner #ragu #pastalover #italianfood" },
    prompt: { id: "start.gallery.g19.prompt", defaultMessage: "Write an Instagram caption for my photo of Sunday pappardelle with slow beef ragù: cozy, recipe in bio, 5 hashtags." },
    image: { src: "/images/app/showcase/pappardelle.webp", width: 640, height: 640 },
    stats: { replies: 186, likes: 4820 },
    ageHours: 3,
  },
  {
    id: "g02",
    platform: "threads",
    kind: "post",
    category: "text",
    source: "notes",
    author: { name: "Tomás Reyes", handle: "tomas.runs", hue: 200, avatar: "/images/app/showcase/avatars/tomas-reyes.webp" },
    text: { id: "start.gallery.g02.text", defaultMessage: "Beginner runners: slow down. If you can’t talk in full sentences, you’re going too fast. Easy days build the engine; hard days only test it." },
    prompt: { id: "start.gallery.g02.prompt", defaultMessage: "Write a Threads post with one running tip for beginners." },
    stats: { replies: 41, reposts: 12, likes: 486 },
    ageHours: 5,
  },
  {
    id: "g23",
    platform: "tiktok",
    kind: "post",
    category: "media",
    source: "clip",
    author: { name: "Hana Sato", handle: "hanacooks", hue: 5, avatar: "/images/app/showcase/avatars/hana-sato.webp" },
    text: { id: "start.gallery.g23.text", defaultMessage: "crispy chili oil noodles in 10 minutes 🔥 wait for the sizzle at the end #noodles #chilioil #easyrecipe #10minutemeals" },
    prompt: { id: "start.gallery.g23.prompt", defaultMessage: "Write a TikTok caption for my video with 4 hashtags: 10-minute crispy chili oil noodles, the sizzle at the end." },
    image: { src: "/images/app/showcase/noodles.webp", width: 540, height: 968 },
    stats: { replies: 1820, likes: 284000, saves: 46200, shares: 9100 },
    ageHours: 18,
  },
  {
    id: "g01",
    platform: "x",
    kind: "post",
    category: "media",
    source: "image",
    author: { name: "Lena Ortiz", handle: "lenaroasts", hue: 32, avatar: "/images/app/showcase/avatars/lena-ortiz.webp" },
    text: { id: "start.gallery.g01.text", defaultMessage: "Our autumn roast is out of the drum. Notes of baked apple, cocoa and a little brown sugar. First bags ship Friday — want one saved for you?" },
    prompt: { id: "start.gallery.g01.prompt", defaultMessage: "Announce our new autumn roast with a photo: notes of baked apple and cocoa, first bags ship Friday. Warm, short, end with a question." },
    image: { src: "/images/app/showcase/coffee-roast.webp", width: 720, height: 402 },
    stats: { replies: 18, reposts: 24, likes: 312, views: 9800 },
    ageHours: 2,
  },
  {
    id: "g03",
    platform: "bluesky",
    kind: "thread",
    category: "text",
    source: "notes",
    author: { name: "Priya Sethi", handle: "priyabuilds.bsky.social", hue: 280, avatar: "/images/app/showcase/avatars/priya-sethi.webp" },
    text: { id: "start.gallery.g03.text", defaultMessage: "I launched my app with zero ad spend. The first 500 users in 6 weeks came from four things, in this order 🧵" },
    prompt: { id: "start.gallery.g03.prompt", defaultMessage: "Turn these launch notes into a 4-part Bluesky thread: no ad spend, 500 users in 6 weeks, a waitlist first, then a weekly build log, a Product Hunt launch and answering every Reddit question." },
    part: "1/4",
    stats: { replies: 27, reposts: 63, likes: 540 },
    ageHours: 3,
  },
  {
    id: "g17",
    platform: "linkedin",
    kind: "post",
    category: "text",
    source: "notes",
    author: {
      name: "Ruth Adeyemi",
      handle: "ruthadeyemi",
      hue: 210,
      avatar: "/images/app/showcase/avatars/ruth-adeyemi.webp",
      headline: { id: "start.gallery.g17.headline", defaultMessage: "Head of Product at Brightloop" },
    },
    text: { id: "start.gallery.g17.text", defaultMessage: "We cut our onboarding from 14 steps to 5.\n\nWhat we removed: every field we could ask for later.\nWhat we kept: the one step where people see their own data.\n\nShip less up front. Ask when it matters." },
    prompt: { id: "start.gallery.g17.prompt", defaultMessage: "Write a LinkedIn post from my notes: onboarding cut from 14 steps to 5, we removed every field we could ask for later, kept the step where people see their own data." },
    stats: { replies: 36, reposts: 21, likes: 412 },
    ageHours: 9,
  },
  {
    id: "g20",
    platform: "instagram",
    kind: "post",
    category: "media",
    source: "image",
    author: { name: "Amara Diallo", handle: "amara.skin", hue: 28, avatar: "/images/app/showcase/avatars/amara-diallo.webp" },
    text: { id: "start.gallery.g20.text", defaultMessage: "My whole morning routine is three steps: a gentle cleanser, a vitamin C serum, a moisturiser with SPF. That’s it ✨ Consistency beats a ten-step shelf. #skincareroutine #morningroutine #glowingskin #skincaretips" },
    prompt: { id: "start.gallery.g20.prompt", defaultMessage: "Write an Instagram post about my 3-step morning skincare routine (cleanser, vitamin C serum, moisturiser with SPF), with an image of a minimal flat lay. 4 hashtags." },
    image: { src: "/images/app/showcase/skincare.webp", width: 720, height: 720 },
    stats: { replies: 248, likes: 9310 },
    ageHours: 5,
  },
  {
    id: "g04",
    platform: "x",
    kind: "thread",
    category: "media",
    source: "image",
    author: { name: "Harbor Bakery", handle: "harborbakery", hue: 60, avatar: "/images/app/showcase/avatars/harbor-bakery.webp", brand: true },
    text: { id: "start.gallery.g04.text", defaultMessage: "How our sourdough gets that open crumb, step by step: a lively starter, autolyse, four folds, a cold proof and a very hot oven 🧵" },
    prompt: { id: "start.gallery.g04.prompt", defaultMessage: "Write a 5-post X thread on how we bake sourdough, with a photo." },
    image: { src: "/images/app/showcase/sourdough.webp", width: 720, height: 720 },
    part: "1/5",
    stats: { replies: 41, reposts: 120, likes: 1240, views: 38000 },
    ageHours: 8,
  },
  {
    id: "g26",
    platform: "facebook",
    kind: "post",
    category: "media",
    source: "photo",
    author: { name: "Rosewood Garden Centre", handle: "rosewoodgarden", hue: 350, avatar: "/images/app/showcase/avatars/rosewood-garden.webp", brand: true },
    text: { id: "start.gallery.g26.text", defaultMessage: "Spring seedlings are in! 🌱 Tomatoes, basil, sweet peas and 40 more, all grown here in our greenhouse.\n\nWe’re open until 7 PM on Thursdays all April. Bring your own trays and get 10% off." },
    prompt: { id: "start.gallery.g26.prompt", defaultMessage: "Write a Facebook post for our garden centre with this photo: spring seedlings are in, open until 7 PM on Thursdays in April, 10% off if you bring your own trays." },
    image: { src: "/images/app/showcase/seedlings.webp", width: 720, height: 538 },
    stats: { replies: 38, reposts: 21, likes: 412 },
    ageHours: 16,
  },
  {
    id: "g05",
    platform: "threads",
    kind: "post",
    category: "media",
    source: "image",
    author: { name: "Green Corner Plants", handle: "greencornerplants", hue: 140, avatar: "/images/app/showcase/avatars/green-corner-plants.webp", brand: true },
    text: { id: "start.gallery.g05.text", defaultMessage: "Plant care workshop this Saturday at 11 🌿 Bring one plant that’s struggling — we’ll repot it together and you’ll leave with a care card. Free, 12 spots." },
    prompt: { id: "start.gallery.g05.prompt", defaultMessage: "Invite our followers on Threads to Saturday’s plant care workshop at 11 (free, 12 spots), with a photo." },
    image: { src: "/images/app/showcase/plant-shop.webp", width: 720, height: 538 },
    stats: { replies: 37, reposts: 19, likes: 214 },
    ageHours: 6,
  },
  {
    id: "g24",
    platform: "tiktok",
    kind: "post",
    category: "media",
    source: "clip",
    author: { name: "Zoe Laurent", handle: "zoe.styles", hue: 40, avatar: "/images/app/showcase/avatars/zoe-laurent.webp" },
    text: { id: "start.gallery.g24.text", defaultMessage: "1 white shirt, 3 outfits 🤍 which one is your Monday? #outfitideas #capsulewardrobe #whiteshirt #ootd" },
    prompt: { id: "start.gallery.g24.prompt", defaultMessage: "Write a TikTok caption for my video with 4 hashtags: one white shirt styled three ways, ask which look is their Monday." },
    image: { src: "/images/app/showcase/white-shirt.webp", width: 540, height: 968 },
    stats: { replies: 2410, likes: 126000, saves: 18700, shares: 3900 },
    ageHours: 7,
  },
  {
    id: "g09",
    platform: "bluesky",
    kind: "post",
    category: "text",
    source: "draft",
    author: { name: "Noor Haddad", handle: "noorwrites.bsky.social", hue: 330, avatar: "/images/app/showcase/avatars/noor-haddad.webp" },
    text: { id: "start.gallery.g09.text", defaultMessage: "I write every first draft by hand. It’s slower, and that’s the point: I can’t edit while I write, so I finally finish." },
    prompt: { id: "start.gallery.g09.prompt", defaultMessage: "A short post about why I write first drafts by hand." },
    stats: { replies: 14, reposts: 31, likes: 268 },
    ageHours: 7,
  },
  {
    id: "g06",
    platform: "x",
    kind: "link",
    category: "text",
    source: "link",
    author: { name: "Jonah Pike", handle: "jonahships", hue: 250, avatar: "/images/app/showcase/avatars/jonah-pike.webp" },
    text: { id: "start.gallery.g06.text", defaultMessage: "2.4 is live. The part I’m proudest of: recurring posts — set it once and it goes out every week. Full notes ↓" },
    prompt: { id: "start.gallery.g06.prompt", defaultMessage: "Write a post about this article: https://quillpike.app/changelog" },
    image: { src: "/images/app/showcase/changelog-desk.webp", width: 800, height: 447 },
    select: "link",
    link: { domain: "quillpike.app", title: { id: "start.gallery.g06.link", defaultMessage: "What’s new in 2.4: recurring posts and a calmer inbox" } },
    stats: { replies: 9, reposts: 15, likes: 132, views: 6100 },
    ageHours: 4,
  },
  {
    id: "g21",
    platform: "instagram",
    kind: "post",
    category: "media",
    source: "photo",
    author: { name: "Marco Silva", handle: "marco.wanders", hue: 195, avatar: "/images/app/showcase/avatars/marco-silva.webp" },
    text: { id: "start.gallery.g21.text", defaultMessage: "Up at 5:40 for this, and I’d do it again tomorrow. The boats hadn’t left yet and the whole cliff turned pink for about six minutes 🌅 #sunrise #coastaltown #travelphotography #slowtravel #italytravel" },
    prompt: { id: "start.gallery.g21.prompt", defaultMessage: "Write an Instagram caption for my sunrise photo of a cliffside village: up at 5:40, the whole cliff turned pink for six minutes. 5 hashtags." },
    image: { src: "/images/app/showcase/cliff-town.webp", width: 640, height: 640 },
    stats: { replies: 132, likes: 6740 },
    ageHours: 14,
  },
  {
    id: "g07",
    platform: "threads",
    kind: "post",
    category: "media",
    source: "photo",
    author: { name: "Ana Kovač", handle: "ana.ceramics", hue: 170, avatar: "/images/app/showcase/avatars/ana-kovac.webp" },
    text: { id: "start.gallery.g07.text", defaultMessage: "Six test glazes out of this week’s firing. I can only turn one into a full collection. Which one?" },
    prompt: { id: "start.gallery.g07.prompt", defaultMessage: "Show my new glaze tests with a photo and ask which one to make." },
    image: { src: "/images/app/showcase/glazes.webp", width: 720, height: 894 },
    stats: { replies: 96, reposts: 8, likes: 731 },
    ageHours: 1,
  },
  {
    id: "g13",
    platform: "bluesky",
    kind: "post",
    category: "media",
    source: "image",
    author: { name: "Maple Street Books", handle: "maplestreetbooks.bsky.social", hue: 45, avatar: "/images/app/showcase/avatars/maple-street-books.webp", brand: true },
    text: { id: "start.gallery.g13.text", defaultMessage: "Friday book club pick is in! We’re reading a quiet, funny novel about a lighthouse keeper and her very loud parrot. Tea’s on us — 7 PM, upstairs." },
    prompt: { id: "start.gallery.g13.prompt", defaultMessage: "Announce our Friday book club pick on Bluesky with a cozy photo: a funny novel about a lighthouse keeper and her loud parrot, 7 PM upstairs, tea on us." },
    image: { src: "/images/app/showcase/bookshop.webp", width: 720, height: 538 },
    stats: { replies: 24, reposts: 11, likes: 158 },
    ageHours: 20,
  },
  {
    id: "g25",
    platform: "tiktok",
    kind: "post",
    category: "media",
    source: "clip",
    author: { name: "Oli Bennett", handle: "olipacks", hue: 22, avatar: "/images/app/showcase/avatars/oli-bennett.webp" },
    text: { id: "start.gallery.g25.text", defaultMessage: "10 days in Japan with only a carry-on. here’s exactly what I packed ✈️ #packingtips #carryononly #japantravel #traveltok" },
    prompt: { id: "start.gallery.g25.prompt", defaultMessage: "Write a TikTok caption for my packing video with 4 hashtags: 10 days in Japan with only a carry-on." },
    image: { src: "/images/app/showcase/packing.webp", width: 540, height: 968 },
    stats: { replies: 960, likes: 58300, saves: 21400, shares: 2700 },
    ageHours: 30,
  },
  {
    id: "g08",
    platform: "x",
    kind: "thread",
    category: "text",
    source: "video",
    author: { name: "Sam Okafor", handle: "samcooks", hue: 15, avatar: "/images/app/showcase/avatars/sam-okafor.webp" },
    text: { id: "start.gallery.g08.text", defaultMessage: "3 weeknight dinners, 20 minutes each, from my new video. Starting with the lemon spinach pasta that fixed my Tuesdays 🧵" },
    prompt: { id: "start.gallery.g08.prompt", defaultMessage: "Turn my YouTube video into a 5-post thread: https://youtube.com/watch?v=…" },
    select: "link",
    video: { thumb: { src: "/images/app/showcase/weeknight-pasta.webp", width: 720, height: 402 }, length: "12:48" },
    part: "1/5",
    stats: { replies: 33, reposts: 88, likes: 1530, views: 41000 },
    ageHours: 9,
  },
  {
    id: "g18",
    platform: "linkedin",
    kind: "post",
    category: "media",
    source: "image",
    author: {
      name: "Northwind Studio",
      handle: "northwindstudio",
      hue: 20,
      avatar: "/images/app/showcase/avatars/northwind-studio.webp",
      brand: true,
      headline: { id: "start.gallery.g18.headline", defaultMessage: "Brand & identity studio" },
    },
    text: { id: "start.gallery.g18.text", defaultMessage: "Our wall at the end of a rebrand: three rounds of sketches, one logo. The client picked our second idea — it took the rest of the wall to be sure." },
    prompt: { id: "start.gallery.g18.prompt", defaultMessage: "A LinkedIn post with a photo of our studio wall after the rebrand project." },
    image: { src: "/images/app/showcase/rebrand-wall.webp", width: 800, height: 447 },
    stats: { replies: 14, reposts: 9, likes: 287 },
    ageHours: 26,
  },
  {
    id: "g22",
    platform: "instagram",
    kind: "post",
    category: "media",
    source: "image",
    author: { name: "Jade Park", handle: "jadepark.moves", hue: 150, avatar: "/images/app/showcase/avatars/jade-park.webp" },
    text: { id: "start.gallery.g22.text", defaultMessage: "5 minutes on the mat after a day at the desk: cat-cow ×10, world’s greatest stretch ×5 a side, thread the needle ×8, a deep squat hold for 60 seconds. Save this for tomorrow 💚 #mobility #deskstretch #yogaeveryday #movedaily" },
    prompt: { id: "start.gallery.g22.prompt", defaultMessage: "Write an Instagram post with a 5-minute mobility routine for desk workers, with an image of a calm home workout corner. End with “save this”, 4 hashtags." },
    image: { src: "/images/app/showcase/mobility.webp", width: 720, height: 720 },
    stats: { replies: 97, likes: 3580 },
    ageHours: 22,
  },
  {
    id: "g12",
    platform: "threads",
    kind: "post",
    category: "media",
    source: "image",
    author: { name: "Leo Brandt", handle: "leo.cycles", hue: 225, avatar: "/images/app/showcase/avatars/leo-brandt.webp" },
    text: { id: "start.gallery.g12.text", defaultMessage: "5-minute check before a weekend ride: chain wear, tyre pressure, brake pads, quick-releases, a spin of each wheel. Saves you a long walk home." },
    prompt: { id: "start.gallery.g12.prompt", defaultMessage: "A Threads post with a photo: a 5-minute bike check before a weekend ride." },
    image: { src: "/images/app/showcase/bike-workshop.webp", width: 720, height: 894 },
    stats: { replies: 22, reposts: 40, likes: 615 },
    ageHours: 10,
  },
  {
    id: "g27",
    platform: "facebook",
    kind: "post",
    category: "media",
    source: "image",
    author: { name: "Sunrise Yoga Collective", handle: "sunriseyoga", hue: 180, avatar: "/images/app/showcase/avatars/sunrise-yoga.webp", brand: true },
    text: { id: "start.gallery.g27.text", defaultMessage: "Free yoga in Riverside Park this Saturday at 9 AM ☀️ All levels, all ages: just bring a mat and some water. Find us under the big oaks by the fountain." },
    prompt: { id: "start.gallery.g27.prompt", defaultMessage: "Write a Facebook post inviting everyone to our free yoga class in Riverside Park, Saturday at 9 AM, all levels, with an image of a community yoga class in a park." },
    image: { src: "/images/app/showcase/park-yoga.webp", width: 640, height: 478 },
    stats: { replies: 57, reposts: 64, likes: 689 },
    ageHours: 28,
  },
  {
    id: "g10",
    platform: "x",
    kind: "post",
    category: "media",
    source: "photo",
    author: { name: "Wildfern Trips", handle: "wildferntrips", hue: 110, avatar: "/images/app/showcase/avatars/wildfern-trips.webp", brand: true },
    text: { id: "start.gallery.g10.text", defaultMessage: "Up at 4:30 for this. Worth every step. Next small-group sunrise hike: the 14th, 8 spots left. #sunrisehike #alpinelake #hikingtrips" },
    prompt: { id: "start.gallery.g10.prompt", defaultMessage: "Write a caption for this sunrise hike photo, with 3 hashtags." },
    image: { src: "/images/app/showcase/mountain-lake.webp", width: 720, height: 720 },
    stats: { replies: 74, reposts: 160, likes: 2310, views: 52000 },
    ageHours: 12,
  },
  {
    id: "g14",
    platform: "bluesky",
    kind: "post",
    category: "media",
    source: "photo",
    author: { name: "Iris Chen", handle: "irisdraws.bsky.social", hue: 350, avatar: "/images/app/showcase/avatars/iris-chen.webp" },
    text: { id: "start.gallery.g14.text", defaultMessage: "Rooftops from my window: 20 minutes, two colours. Loose first, details never. This sketchbook is where I’m allowed to be bad at it." },
    prompt: { id: "start.gallery.g14.prompt", defaultMessage: "Post my sketchbook page with a short note on the process." },
    image: { src: "/images/app/showcase/sketchbook.webp", width: 720, height: 538 },
    stats: { replies: 19, reposts: 45, likes: 702 },
    ageHours: 6,
  },
  {
    id: "g11",
    platform: "x",
    kind: "post",
    category: "text",
    source: "topic",
    author: { name: "Mira Novak", handle: "miramakes", hue: 95, avatar: "/images/app/showcase/avatars/mira-novak.webp" },
    text: { id: "start.gallery.g11.text", defaultMessage: "30 days of posting every day. What changed:\n· replies went up 4×\n· two clients found me\n· I stopped agonising over each post\nThe trick: plan the week on Sunday." },
    prompt: { id: "start.gallery.g11.prompt", defaultMessage: "Write a post about what I learned from 30 days of posting daily: replies went up 4x, two clients found me, and planning the week on Sunday made it easy." },
    stats: { replies: 52, reposts: 97, likes: 1120, views: 28000 },
    ageHours: 3,
  },
  {
    id: "g16",
    platform: "threads",
    kind: "link",
    category: "text",
    source: "link",
    author: { name: "Kai Morgan", handle: "kai.podcasts", hue: 265, avatar: "/images/app/showcase/avatars/kai-morgan.webp" },
    text: { id: "start.gallery.g16.text", defaultMessage: "New episode: how a solo designer grew to 20k followers posting three times a week — and why she never posts on weekends." },
    prompt: { id: "start.gallery.g16.prompt", defaultMessage: "Write a Threads post for our new podcast episode: https://quietdesk.fm/42" },
    image: { src: "/images/app/showcase/podcast-mic.webp", width: 720, height: 894 },
    select: "link",
    link: { domain: "quietdesk.fm", title: { id: "start.gallery.g16.link", defaultMessage: "Ep. 42 — Building an audience without burning out" } },
    stats: { replies: 8, reposts: 19, likes: 247 },
    ageHours: 11,
  },
  {
    id: "g15",
    platform: "x",
    kind: "post",
    category: "text",
    source: "topic",
    author: { name: "Dana Fields", handle: "danafit", hue: 300, avatar: "/images/app/showcase/avatars/dana-fields.webp" },
    text: { id: "start.gallery.g15.text", defaultMessage: "Monday habit, just one: put your running shoes by the door tonight. Tomorrow-you only has to put them on." },
    prompt: { id: "start.gallery.g15.prompt", defaultMessage: "A motivating Monday post with one simple habit." },
    stats: { replies: 11, reposts: 38, likes: 404, views: 12000 },
    ageHours: 1,
  },
];
