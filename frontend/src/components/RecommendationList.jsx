import { productImage } from '../utils/productImage';
import { useState } from 'react';
import { ShoppingBag, Star, Lightbulb, Check, ArrowRightLeft, ThumbsUp, ThumbsDown } from 'lucide-react';

const FALLBACK_IMAGE =
  'data:image/svg+xml;utf8,' +
  encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="160"><rect width="100%" height="100%" fill="#1f2937"/><text x="50%" y="54%" font-family="sans-serif" font-size="14" fill="#9ca3af" text-anchor="middle">No image</text></svg>'
  );

function RecommendationCard({ rec, product, onSelectProduct }) {
  const [imgSrc, setImgSrc] = useState(productImage(product));
  const outOfStock = !product.stock;
  return (
    <article className={`rec-card${rec.recommended ? ' is-recommended' : ''}`}>
      <div className="rec-card-head">
        <span className={`rec-role${rec.recommended ? ' primary' : ''}`}>
          {rec.recommended && <Star size={12} fill="currentColor" />}
          {rec.recommended ? `My pick · ${rec.role}` : rec.role}
        </span>
      </div>

      <div className="rec-card-body">
        <img
          className="rec-thumb"
          src={imgSrc}
          alt={product.name}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          onError={() => setImgSrc(FALLBACK_IMAGE)}
        />
        <div className="rec-main">
          <h4 className="rec-name">{product.name}</h4>
          <p className="rec-price">{rec.price_note}</p>

          <p className="rec-why-title">Why it fits you</p>
          <ul className="rec-reasons">
            {rec.reasons.map((r) => (
              <li key={r}>
                <Check size={13} />
                <span>{r}</span>
              </li>
            ))}
          </ul>

          {rec.tradeoff && (
            <p className="rec-tradeoff">
              <ArrowRightLeft size={12} />
              <span>{rec.tradeoff}</span>
            </p>
          )}
        </div>
      </div>

      <div className="rec-actions">
        <span className="rec-stock">{outOfStock ? 'Out of stock' : `${product.stock} in stock`}</span>
        <button
          type="button"
          className="buy-now-btn rec-buy"
          disabled={outOfStock}
          onClick={() => onSelectProduct(product, 1)}
        >
          <ShoppingBag size={14} />
          <span>{rec.recommended ? 'Buy my pick' : 'Choose this'}</span>
        </button>
      </div>
    </article>
  );
}

/** Thumbs up/down on a shortlist: an explicit reward signal for the ranking learner. */
function HelpfulPrompt({ onFeedback }) {
  const [sent, setSent] = useState(null);
  if (!onFeedback) return null;
  if (sent) {
    return <p className="rec-feedback-thanks">Thanks — I'll use that to recommend better.</p>;
  }
  const send = (signal) => {
    setSent(signal);
    onFeedback(signal);
  };
  return (
    <div className="rec-feedback" role="group" aria-label="Was this shortlist helpful?">
      <span>Was this shortlist helpful?</span>
      <button type="button" onClick={() => send('thumbs_up')} aria-label="Yes, helpful">
        <ThumbsUp size={14} />
      </button>
      <button type="button" onClick={() => send('thumbs_down')} aria-label="No, not helpful">
        <ThumbsDown size={14} />
      </button>
    </div>
  );
}

/**
 * Explained shortlist from the shopping advisor: a short "new to this?" guide,
 * then 2–3 picks, each with plain-language reasons tied to the shopper's needs.
 */
export default function RecommendationList({ recommendations, products, guide, considered, onSelectProduct, onFeedback }) {
  const bySku = Object.fromEntries((products || []).map((p) => [p.sku, p]));
  // The headline pick goes first, so a shopper who doesn't want to compare can stop at card one.
  const items = (recommendations || [])
    .filter((r) => bySku[r.sku])
    .sort((a, b) => Number(Boolean(b.recommended)) - Number(Boolean(a.recommended)));
  if (items.length === 0) return null;

  return (
    <div className="rec-list">
      {considered > items.length && (
        <p className="rec-narrowed">
          Narrowed {considered.toLocaleString('en-IN')} matching products down to {items.length} for you.
        </p>
      )}

      {guide && (
        <div className="rec-guide">
          <Lightbulb size={16} />
          <div>
            <p className="rec-guide-title">{guide.title}</p>
            <p>{guide.what}</p>
            <p>{guide.look_for}</p>
          </div>
        </div>
      )}

      {items.map((rec) => (
        <RecommendationCard key={rec.sku} rec={rec} product={bySku[rec.sku]} onSelectProduct={onSelectProduct} />
      ))}

      <HelpfulPrompt onFeedback={onFeedback} />
    </div>
  );
}
