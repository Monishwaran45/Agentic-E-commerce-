import { ICONS } from './productIcons';

// The catalog's stock photos were assigned at random (earbuds showing sneakers, etc.),
// which misleads shoppers. Until real product photography exists we show a clean,
// honest tile: a category colour plus an icon for what the product actually is.

const CATEGORY_STYLE = {
  electronics: { icon: 'headphones', from: '#1d4ed8', to: '#60a5fa' },
  accessories: { icon: 'shopping-bag', from: '#9a3412', to: '#fb923c' },
  bags: { icon: 'shopping-bag', from: '#9a3412', to: '#fb923c' },
  'gaming & tech': { icon: 'gamepad-2', from: '#5b21b6', to: '#a78bfa' },
  'books & stationery': { icon: 'book-open', from: '#854d0e', to: '#facc15' },
  footwear: { icon: 'footprints', from: '#0f766e', to: '#5eead4' },
  apparel: { icon: 'shirt', from: '#be185d', to: '#f9a8d4' },
  'home & living': { icon: 'sofa', from: '#3f6212', to: '#a3e635' },
  home: { icon: 'house', from: '#3f6212', to: '#a3e635' },
  'watches & jewelry': { icon: 'watch', from: '#334155', to: '#cbd5e1' },
  'sports & fitness': { icon: 'dumbbell', from: '#b91c1c', to: '#fca5a5' },
  fitness: { icon: 'dumbbell', from: '#b91c1c', to: '#fca5a5' },
  'beauty & personal care': { icon: 'sparkles', from: '#a21caf', to: '#f0abfc' },
};
const DEFAULT_STYLE = { icon: 'package', from: '#374151', to: '#9ca3af' };

// The name says more than the category ("Wireless Earbuds" filed under accessories).
const NAME_ICON = [
  [/ear ?buds?|headphone|headset|speaker|audio/, 'headphones'],
  [/watch/, 'watch'],
  [/shoe|sneaker|boot|sandal|slipper|footwear/, 'footprints'],
  [/bag|backpack|wallet|purse|luggage/, 'shopping-bag'],
  [/shirt|t-shirt|jacket|hoodie|jeans|dress|kurta|top\b/, 'shirt'],
  [/book|notebook|journal|pen\b|planner/, 'book-open'],
  [/controller|gamepad|gaming|console|keyboard|mouse/, 'gamepad-2'],
  [/dumbbell|yoga|mat\b|kettlebell|resistance/, 'dumbbell'],
];

const cache = new Map();

export function productImage(item) {
  const name = (item?.name || '').toLowerCase();
  const style = CATEGORY_STYLE[(item?.category || '').toLowerCase()] || DEFAULT_STYLE;
  const icon = NAME_ICON.find(([re]) => re.test(name))?.[1] || style.icon;
  const key = `${icon}|${style.from}|${style.to}`;
  if (cache.has(key)) return cache.get(key);
  const svg =
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 160">` +
    `<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${style.from}"/><stop offset="1" stop-color="${style.to}"/></linearGradient></defs>` +
    `<rect width="160" height="160" fill="url(#g)"/>` +
    `<circle cx="80" cy="80" r="44" fill="#ffffff" fill-opacity="0.16"/>` +
    `<g transform="translate(52 52) scale(2.333)" fill="none" stroke="#ffffff" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${ICONS[icon]}</g>` +
    `</svg>`;
  const uri = `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
  cache.set(key, uri);
  return uri;
}
