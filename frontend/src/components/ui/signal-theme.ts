/* Signal theme values shared by the board and by pages that only need the colours (e.g. sign-in),
   so those pages don't pull in the board's animation code. */

export const SIGNAL = {
  canvas: "#eceeea",
  card: "#f6f6f2",
  cell: "#fafaf7",
  ink: "#171715",
  soft: "#63615b",
  muted: "#8f8d86",
  acid: "#c3dd1f",
  amber: "#e0a86a",
  rust: "#d08a4e",
  stone: "#bdbab4",
  track: "#e6e6e0",
  light: "#b9beb2",
} as const;

export const GRAIN =
  "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='90' height='90'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='1.1' numOctaves='2' stitchTiles='stitch'/%3E%3CfeColorMatrix type='saturate' values='0'/%3E%3C/filter%3E%3Crect width='90' height='90' filter='url(%23n)'/%3E%3C/svg%3E\")";

/* Soft lights instead of hard gradients: four steps each, so they hold colour in the middle and
   thin out quickly towards the edge. Sizes are in pixels so the light stays equally soft in every
   card, whatever its width. */
export const MESH = {
  cool:
    "radial-gradient(730px 560px at -7% -8%, rgba(126,165,191,.98) 0%, rgba(126,165,191,.59) 36%, rgba(126,165,191,.13) 64%, rgba(126,165,191,0) 79%)," +
    "radial-gradient(680px 540px at 96% 7%, rgba(244,151,78,.95) 0%, rgba(244,151,78,.52) 37%, rgba(244,151,78,.09) 65%, rgba(244,151,78,0) 79%)," +
    "radial-gradient(760px 600px at 104% 112%, rgba(229,116,91,.89) 0%, rgba(229,116,91,.41) 42%, rgba(229,116,91,0) 77%)," +
    "#9d9990",
  sand:
    "radial-gradient(690px 540px at 3% -4%, rgba(231,200,155,.92) 0%, rgba(231,200,155,.45) 41%, rgba(231,200,155,0) 76%)," +
    "radial-gradient(680px 540px at 106% 100%, rgba(220,214,52,.88) 0%, rgba(220,214,52,.36) 40%, rgba(220,214,52,0) 75%)," +
    "radial-gradient(640px 530px at -6% 106%, rgba(121,150,105,.78) 0%, rgba(121,150,105,.24) 43%, rgba(121,150,105,0) 76%)," +
    "#aea084",
  clay:
    "radial-gradient(720px 550px at 102% -5%, rgba(231,143,93,.91) 0%, rgba(231,143,93,.45) 41%, rgba(231,143,93,.08) 66%, rgba(231,143,93,0) 77%)," +
    "radial-gradient(720px 570px at -5% 106%, rgba(95,127,147,.94) 0%, rgba(95,127,147,.43) 42%, rgba(95,127,147,.07) 67%, rgba(95,127,147,0) 78%)," +
    "#999992",
  gold:
    "radial-gradient(820px 610px at 3% 106%, rgba(239,157,66,.85) 0%, rgba(239,157,66,.38) 40%, rgba(239,157,66,.07) 66%, rgba(239,157,66,0) 78%)," +
    "radial-gradient(800px 600px at 104% 3%, rgba(170,199,106,.78) 0%, rgba(170,199,106,.29) 42%, rgba(170,199,106,.05) 66%, rgba(170,199,106,0) 78%)," +
    "radial-gradient(640px 500px at 55% 35%, rgba(219,196,125,.19), transparent 72%)," +
    "#aea07f",
  rose:
    "radial-gradient(290px 235px at 50% 51%, rgba(255,173,188,.95) 0%, rgba(247,119,145,.74) 28%, rgba(236,93,127,.39) 52%, rgba(225,80,117,.08) 73%, rgba(225,80,117,0) 84%)," +
    "radial-gradient(280px 210px at 7% -3%, rgba(255,221,222,.26), rgba(255,221,222,0) 72%)," +
    "radial-gradient(260px 210px at 105% 105%, rgba(173,43,86,.13), rgba(173,43,86,0) 72%)," +
    "#db7189",
  mist:
    "radial-gradient(700px 560px at 8% -6%, rgba(150,175,196,.92) 0%, rgba(150,175,196,.4) 42%, rgba(150,175,196,0) 78%)," +
    "radial-gradient(660px 540px at 102% 104%, rgba(178,160,196,.86) 0%, rgba(178,160,196,.32) 44%, rgba(178,160,196,0) 78%)," +
    "#8f9299",
} as const;
