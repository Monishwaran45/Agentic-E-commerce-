import React, { useState } from 'react';
import { MapPin, ShieldCheck, Navigation, Crosshair, CheckCircle2, User, Clock, Truck, ZoomIn, ZoomOut } from 'lucide-react';

export default function GpsGeoFenceMap({
  disputeId,
  buyerName = 'Marcus Vance',
  address = 'Indiranagar, Bengaluru, KA 560038',
  trackingNumber = 'BLR993821',
  carrier = 'BlueDart Express',
  gps = { latitude: 12.9716, longitude: 77.5946, radiusMeters: 15 },
}) {
  const [zoomLevel, setZoomLevel] = useState(1);
  const [activeLayer, setActiveLayer] = useState('radar'); // 'radar' | 'satellite' | 'route'

  return (
    <div style={{
      background: 'var(--bg-subtle)',
      border: '1px solid var(--border-subtle)',
      borderRadius: '12px',
      overflow: 'hidden',
      position: 'relative',
      fontFamily: 'inherit',
      boxShadow: 'var(--shadow-sm)',
    }}>
      {/* Top Header Controls */}
      <div style={{
        padding: '10px 14px',
        background: 'var(--bg-card)',
        borderBottom: '1px solid var(--border-subtle)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: '8px',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <div style={{
            width: '8px',
            height: '8px',
            borderRadius: '50%',
            background: 'var(--accent-success)',
            boxShadow: '0 0 8px var(--accent-success)',
          }} />
          <span style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-main)', letterSpacing: '0.5px' }}>
            CARRIER GPS GEO-FENCE VERIFICATION
          </span>
          <span style={{
            fontSize: '10px',
            padding: '2px 6px',
            borderRadius: '4px',
            background: 'color-mix(in srgb, var(--accent-success) 15%, transparent)',
            color: 'var(--accent-success)',
            fontWeight: 600,
            border: '1px solid color-mix(in srgb, var(--accent-success) 30%, transparent)',
          }}>
            VERIFIED INSIDE ZONE
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <div style={{ display: 'inline-flex', background: '#131e36', borderRadius: '6px', padding: '2px', border: '1px solid var(--border-subtle)' }}>
            <button
              onClick={() => setActiveLayer('radar')}
              style={{
                background: activeLayer === 'radar' ? 'var(--accent-info)' : 'transparent',
                color: activeLayer === 'radar' ? '#ffffff' : 'var(--text-muted)',
                border: 'none',
                padding: '3px 8px',
                borderRadius: '4px',
                fontSize: '11px',
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              Radar Grid
            </button>
            <button
              onClick={() => setActiveLayer('satellite')}
              style={{
                background: activeLayer === 'satellite' ? 'var(--accent-info)' : 'transparent',
                color: activeLayer === 'satellite' ? '#ffffff' : 'var(--text-muted)',
                border: 'none',
                padding: '3px 8px',
                borderRadius: '4px',
                fontSize: '11px',
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              Dark Sat
            </button>
          </div>

          <button
            onClick={() => setZoomLevel((z) => Math.min(1.5, z + 0.2))}
            style={{ background: 'var(--border-subtle)', border: 'none', color: 'var(--text-muted)', padding: '4px', borderRadius: '4px', cursor: 'pointer' }}
            title="Zoom In"
          >
            <ZoomIn size={14} />
          </button>
          <button
            onClick={() => setZoomLevel((z) => Math.max(0.8, z - 0.2))}
            style={{ background: 'var(--border-subtle)', border: 'none', color: 'var(--text-muted)', padding: '4px', borderRadius: '4px', cursor: 'pointer' }}
            title="Zoom Out"
          >
            <ZoomOut size={14} />
          </button>
        </div>
      </div>

      {/* Interactive Vector Geo-Map Display */}
      <div style={{
        height: '240px',
        position: 'relative',
        background: activeLayer === 'radar'
          ? 'radial-gradient(circle at center, #101e38 0%, #070d1a 100%)'
          : 'linear-gradient(135deg, #09111e 0%, #030710 100%)',
        overflow: 'hidden',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
      }}>
        {/* Grid lines */}
        <svg width="100%" height="100%" style={{ position: 'absolute', top: 0, left: 0, opacity: 0.25 }}>
          <defs>
            <pattern id="gridPattern" width="40" height="40" patternUnits="userSpaceOnUse">
              <path d="M 40 0 L 0 0 0 40" fill="none" stroke="#38bdf8" strokeWidth="0.5" />
            </pattern>
          </defs>
          <rect width="100%" height="100%" fill="url(#gridPattern)" />
        </svg>

        {/* Concentric Radar Rings */}
        <div style={{
          position: 'absolute',
          width: `${160 * zoomLevel}px`,
          height: `${160 * zoomLevel}px`,
          borderRadius: '50%',
          border: '1px dashed color-mix(in srgb, var(--accent-info) 40%, transparent)',
          pointerEvents: 'none',
        }} />
        <div style={{
          position: 'absolute',
          width: `${240 * zoomLevel}px`,
          height: `${240 * zoomLevel}px`,
          borderRadius: '50%',
          border: '1px solid color-mix(in srgb, var(--accent-info) 20%, transparent)',
          pointerEvents: 'none',
        }} />

        {/* Carrier Breadcrumb Route Path */}
        <svg
          style={{
            position: 'absolute',
            width: '100%',
            height: '100%',
            pointerEvents: 'none',
            transform: `scale(${zoomLevel})`,
          }}
        >
          <path
            d="M 60 190 Q 140 170 200 130 T 320 120"
            fill="none"
            stroke="#f59e0b"
            strokeWidth="2.5"
            strokeDasharray="4 4"
            opacity="0.8"
          />
          {/* Waypoint 1: Local Hub */}
          <circle cx="60" cy="190" r="4" fill="#64748b" />
          {/* Waypoint 2: In-Transit */}
          <circle cx="200" cy="130" r="4" fill="#f59e0b" />
        </svg>

        {/* Geo-fence circular zone */}
        <div style={{
          position: 'absolute',
          width: `${110 * zoomLevel}px`,
          height: `${110 * zoomLevel}px`,
          borderRadius: '50%',
          background: 'color-mix(in srgb, var(--accent-success) 15%, transparent)',
          border: '2px solid var(--accent-success)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          boxShadow: '0 0 20px color-mix(in srgb, var(--accent-success) 30%, transparent)',
          transform: `scale(${zoomLevel})`,
        }}>
          <span style={{
            position: 'absolute',
            top: '-20px',
            fontSize: '9px',
            fontWeight: 700,
            color: 'var(--accent-success)',
            background: 'rgba(6, 78, 59, 0.8)',
            padding: '1px 6px',
            borderRadius: '4px',
            border: '1px solid #059669',
            whiteSpace: 'nowrap',
          }}>
            15m Registered Geo-Fence
          </span>
        </div>

        {/* Delivery Drop-off Pin */}
        <div style={{
          position: 'relative',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          zIndex: 10,
        }}>
          <div style={{
            background: 'var(--accent-success)',
            color: '#ffffff',
            padding: '6px',
            borderRadius: '50%',
            boxShadow: '0 0 16px var(--accent-success)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
          }}>
            <MapPin size={18} strokeWidth={2.5} />
          </div>
          <div style={{
            marginTop: '6px',
            background: 'rgba(15, 23, 42, 0.95)',
            border: '1px solid var(--border-strong)',
            padding: '4px 8px',
            borderRadius: '6px',
            fontSize: '10px',
            fontWeight: 700,
            color: 'var(--text-main)',
            textAlign: 'center',
            boxShadow: 'var(--shadow-sm)',
          }}>
            <div>Drop-off Location: {gps.latitude.toFixed(4)}, {gps.longitude.toFixed(4)}</div>
            <div style={{ color: 'var(--text-muted)', fontSize: '9px' }}>Delivered to Front Door & Signed</div>
          </div>
        </div>

        {/* Telemetry HUD Overlays in corners */}
        <div style={{
          position: 'absolute',
          bottom: '8px',
          left: '10px',
          background: 'rgba(15, 23, 42, 0.85)',
          padding: '6px 10px',
          borderRadius: '6px',
          border: '1px solid var(--border-subtle)',
          fontSize: '10px',
          color: 'var(--text-muted)',
          display: 'flex',
          flexDirection: 'column',
          gap: '2px',
        }}>
          <div><strong style={{ color: 'var(--text-main)' }}>Lat/Lng:</strong> {gps.latitude.toFixed(6)}° N, {gps.longitude.toFixed(6)}° E</div>
          <div><strong style={{ color: 'var(--text-main)' }}>Carrier:</strong> {carrier} (AWB: {trackingNumber})</div>
          <div><strong style={{ color: 'var(--accent-success)' }}>Status:</strong> Proof Uploaded & Signed</div>
        </div>

        <div style={{
          position: 'absolute',
          bottom: '8px',
          right: '10px',
          background: 'rgba(15, 23, 42, 0.85)',
          padding: '6px 10px',
          borderRadius: '6px',
          border: '1px solid var(--border-subtle)',
          fontSize: '10px',
          color: 'var(--text-muted)',
          textAlign: 'right',
        }}>
          <div><strong style={{ color: 'var(--accent-info)' }}>Accuracy:</strong> ±2.1 meters</div>
          <div><strong style={{ color: 'var(--text-main)' }}>Timestamp:</strong> 2026-11-18 16:45 IST</div>
        </div>
      </div>

      {/* Bottom Proof Strip with Recipient Digital Signature */}
      <div style={{
        padding: '10px 14px',
        background: 'var(--bg-card)',
        borderTop: '1px solid var(--border-subtle)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: '12px',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <User size={15} color="#38bdf8" />
          <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
            Recipient: <strong style={{ color: '#ffffff' }}>{buyerName}</strong>
          </span>
          <span style={{ fontSize: '11px', color: 'var(--text-dim)' }}>•</span>
          <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>{address}</span>
        </div>

        {/* Digital Signature Canvas Preview */}
        <div style={{
          display: 'flex',
          alignItems: 'center',
          gap: '8px',
          background: 'var(--bg-card)',
          padding: '4px 10px',
          borderRadius: '6px',
          border: '1px solid var(--border-subtle)',
        }}>
          <span style={{ fontSize: '10px', color: 'var(--text-muted)', fontWeight: 600 }}>CARRIER SIGNATURE:</span>
          <span style={{
            fontFamily: 'Caveat, "Brush Script MT", cursive, sans-serif',
            fontSize: '15px',
            color: 'var(--accent-info)',
            fontWeight: 700,
            transform: 'rotate(-3deg)',
            display: 'inline-block',
          }}>
            {buyerName}
          </span>
          <CheckCircle2 size={13} color="#22c55e" />
        </div>
      </div>
    </div>
  );
}
