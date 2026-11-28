import React, { useState } from 'react';
import {
  Users,
  ShieldAlert,
  ShieldCheck,
  Scale,
  DollarSign,
  Truck,
  Sparkles,
  Play,
  RotateCcw,
  Sliders,
  CheckCircle2,
  Radio,
} from 'lucide-react';

const AGENTS = [
  {
    id: 'fraud',
    name: 'FraudSentinel',
    role: 'Risk & Identity Guard',
    icon: ShieldAlert,
    color: 'var(--accent-blocked)',
    bg: 'color-mix(in srgb, var(--accent-blocked) 15%, transparent)',
    status: 'ACTIVE',
  },
  {
    id: 'logistics',
    name: 'LogisticsAuditor',
    role: 'Carrier GPS & Telemetry',
    icon: Truck,
    color: 'var(--accent-info)',
    bg: 'color-mix(in srgb, var(--accent-info) 15%, transparent)',
    status: 'ACTIVE',
  },
  {
    id: 'pricing',
    name: 'PricingStrategist',
    role: 'Margin & Concession Analyst',
    icon: DollarSign,
    color: 'var(--accent-success)',
    bg: 'color-mix(in srgb, var(--accent-success) 15%, transparent)',
    status: 'ACTIVE',
  },
  {
    id: 'legal',
    name: 'LegalArbitrator',
    role: 'Statutory Defense & Precedent',
    icon: Scale,
    color: 'var(--accent-violet)',
    bg: 'color-mix(in srgb, var(--accent-violet) 15%, transparent)',
    status: 'ACTIVE',
  },
];

export default function MultiAgentWarRoom() {
  const [isDeliberating, setIsDeliberating] = useState(false);
  const [riskTolerance, setRiskTolerance] = useState(30); // 0 (Conservative) - 100 (Aggressive)
  const [maxConcession, setMaxConcession] = useState(15); // %
  const [consensusScore, setConsensusScore] = useState(98);
  const [consensusDecision, setConsensusDecision] = useState('DEFEND_AND_ENFORCE');

  const [deliberationLogs, setDeliberationLogs] = useState([
    {
      agent: 'FraudSentinel',
      color: 'var(--accent-blocked)',
      message: 'Scanned device fingerprint and transaction velocity. Anomaly score: 12/100 (LOW RISK). Buyer account is in good standing.',
      vote: 'DEFEND',
      time: '16:40:12',
    },
    {
      agent: 'LogisticsAuditor',
      color: 'var(--accent-info)',
      message: 'Verified BlueDart AWB #BLR-892019482. Dropoff GPS (12.9716, 77.5946) matches delivery zone within 15m radius. Signature: M. Vance.',
      vote: 'DEFEND',
      time: '16:40:13',
    },
    {
      agent: 'PricingStrategist',
      color: 'var(--accent-success)',
      message: 'Evaluated product SKU margins. Cost of defense is less than 4% of item value. Recommending strong refute rather than concession.',
      vote: 'DEFEND',
      time: '16:40:14',
    },
    {
      agent: 'LegalArbitrator',
      color: 'var(--accent-violet)',
      message: 'Precedent match confirmed with PayPal Seller Protection §11.2. Statutory proof requirements fully met. Consensus verified.',
      vote: 'DEFEND',
      time: '16:40:15',
    },
  ]);

  const handleRunDeliberation = () => {
    setIsDeliberating(true);
    setDeliberationLogs([]);

    const script = [
      {
        agent: 'FraudSentinel',
        color: 'var(--accent-blocked)',
        message: `Analyzing debtor behavior under ${riskTolerance < 40 ? 'CONSERVATIVE' : 'BALANCED'} policy profile. Zero fraud flags detected.`,
        vote: 'DEFEND',
      },
      {
        agent: 'LogisticsAuditor',
        color: 'var(--accent-info)',
        message: 'Carrier GPS telemetry reconciled. Verified physical delivery signature matches billing customer record.',
        vote: 'DEFEND',
      },
      {
        agent: 'PricingStrategist',
        color: 'var(--accent-success)',
        message: `Policy ceiling check: Concession cap set at ${maxConcession}%. Automated voucher not required as seller evidence is watertight.`,
        vote: 'DEFEND',
      },
      {
        agent: 'LegalArbitrator',
        color: 'var(--accent-violet)',
        message: 'Statutory affidavit compiled. 4/4 unanimous votes recorded. Sealing defense recommendation.',
        vote: 'DEFEND',
      },
    ];

    let step = 0;
    const interval = setInterval(() => {
      if (step < script.length) {
        const item = script[step];
        const now = new Date();
        const timeStr = `${now.getHours().toString().padStart(2, '0')}:${now.getMinutes().toString().padStart(2, '0')}:${now.getSeconds().toString().padStart(2, '0')}`;
        setDeliberationLogs((prev) => [...prev, { ...item, time: timeStr }]);
        step++;
      } else {
        clearInterval(interval);
        setIsDeliberating(false);
        setConsensusScore(100);
        setConsensusDecision('UNANIMOUS DEFENSE AUTHORIZED');
      }
    }, 600);
  };

  return (
    <div style={{
      background: 'var(--bg-card)',
      border: '1px solid var(--border-subtle)',
      borderRadius: '16px',
      padding: '24px',
      color: 'var(--text-main)',
      fontFamily: 'inherit',
      boxShadow: 'var(--shadow-sm)',
    }}>
      {/* Top Header */}
      <div style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: '12px',
        borderBottom: '1px solid var(--border-subtle)',
        paddingBottom: '16px',
        marginBottom: '20px',
      }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <div style={{
            background: 'linear-gradient(135deg, var(--accent-violet) 0%, var(--accent-info) 100%)',
            color: '#ffffff',
            padding: '6px',
            borderRadius: '8px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
          }}>
            <Users size={18} strokeWidth={2.5} />
          </div>
          <div>
            <h3 style={{ margin: 0, fontSize: '16px', fontWeight: 700, color: 'var(--text-main)' }}>
              Multi-Agent Collaborative War Room
            </h3>
            <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
              Autonomous Peer-to-Peer Consensus Engine • 4 Specialized AI Agents
            </span>
          </div>
        </div>

        <button
          onClick={handleRunDeliberation}
          disabled={isDeliberating}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '6px',
            background: isDeliberating ? 'var(--border-subtle)' : 'var(--accent-info)',
            color: isDeliberating ? 'var(--text-dim)' : '#ffffff',
            border: 'none',
            padding: '8px 16px',
            borderRadius: '8px',
            fontSize: '12px',
            fontWeight: 700,
            cursor: isDeliberating ? 'not-allowed' : 'pointer',
            transition: 'all 0.15s ease',
          }}
        >
          <Play size={13} fill={isDeliberating ? 'none' : '#ffffff'} />
          <span>{isDeliberating ? 'Agents Deliberating...' : 'Trigger Multi-Agent Deliberation'}</span>
        </button>
      </div>

      {/* 4 Agent Status Cards */}
      <div style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
        gap: '12px',
        marginBottom: '20px',
      }}>
        {AGENTS.map((agent) => {
          const Icon = agent.icon;
          return (
            <div
              key={agent.id}
              style={{
                background: 'var(--bg-card)',
                border: '1px solid var(--border-subtle)',
                borderRadius: '10px',
                padding: '12px',
                position: 'relative',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '6px' }}>
                <div style={{
                  background: agent.bg,
                  color: agent.color,
                  padding: '6px',
                  borderRadius: '6px',
                }}>
                  <Icon size={14} />
                </div>
                <div>
                  <div style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-main)' }}>{agent.name}</div>
                  <div style={{ fontSize: '10px', color: 'var(--text-muted)' }}>{agent.role}</div>
                </div>
              </div>
              <div style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '4px',
                fontSize: '9px',
                fontWeight: 700,
                color: 'var(--accent-success)',
                background: 'color-mix(in srgb, var(--accent-success) 10%, transparent)',
                padding: '2px 6px',
                borderRadius: '4px',
              }}>
                <span style={{ width: '4px', height: '4px', borderRadius: '50%', background: 'var(--accent-success)' }} />
                <span>ONLINE & MONITORED</span>
              </div>
            </div>
          );
        })}
      </div>

      {/* Policy Governance Sliders */}
      <div style={{
        background: 'var(--bg-subtle)',
        border: '1px solid var(--border-subtle)',
        borderRadius: '12px',
        padding: '16px',
        marginBottom: '20px',
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))',
        gap: '16px',
      }}>
        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px', marginBottom: '6px' }}>
            <span style={{ color: 'var(--text-muted)', fontWeight: 600 }}>Risk Tolerance Profile</span>
            <strong style={{ color: 'var(--accent-info)' }}>{riskTolerance < 40 ? 'Conservative' : riskTolerance < 70 ? 'Balanced' : 'Aggressive'} ({riskTolerance}%)</strong>
          </div>
          <input
            type="range"
            min="10"
            max="90"
            value={riskTolerance}
            onChange={(e) => setRiskTolerance(Number(e.target.value))}
            style={{ width: '100%', accentColor: 'var(--accent-info)' }}
          />
        </div>

        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '11px', marginBottom: '6px' }}>
            <span style={{ color: 'var(--text-muted)', fontWeight: 600 }}>Autonomous Concession Ceiling</span>
            <strong style={{ color: 'var(--accent-success)' }}>{maxConcession}% Max Margin</strong>
          </div>
          <input
            type="range"
            min="5"
            max="30"
            value={maxConcession}
            onChange={(e) => setMaxConcession(Number(e.target.value))}
            style={{ width: '100%', accentColor: 'var(--accent-success)' }}
          />
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', justifyContent: 'center' }}>
          <div style={{ fontSize: '10px', color: 'var(--text-dim)', textTransform: 'uppercase', fontWeight: 700 }}>
            Active Consensus State
          </div>
          <div style={{ fontSize: '14px', fontWeight: 800, color: 'var(--accent-info)', marginTop: '2px' }}>
            {consensusDecision} ({consensusScore}%)
          </div>
        </div>
      </div>

      {/* Live Peer-to-Peer Agent Deliberation Feed */}
      <div style={{
        background: 'var(--bg-subtle)',
        border: '1px solid var(--border-subtle)',
        borderRadius: '10px',
        overflow: 'hidden',
      }}>
        <div style={{
          padding: '10px 14px',
          background: 'var(--bg-subtle)',
          borderBottom: '1px solid var(--border-subtle)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}>
          <span style={{ fontSize: '11px', fontWeight: 700, color: 'var(--text-muted)', letterSpacing: '0.5px' }}>
            PEER-TO-PEER AGENT CONSENSUS PROTOCOL
          </span>
          <span style={{ fontSize: '10px', color: 'var(--accent-success)', fontWeight: 600 }}>
            ✓ 4 Agents Connected & Synced
          </span>
        </div>

        <div style={{ padding: '14px', display: 'flex', flexDirection: 'column', gap: '10px' }}>
          {deliberationLogs.map((log, idx) => (
            <div
              key={idx}
              style={{
                background: 'var(--bg-card)',
                borderLeft: `3px solid ${log.color}`,
                borderRadius: '6px',
                padding: '10px 12px',
                fontSize: '12px',
                lineHeight: 1.4,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '4px' }}>
                <span style={{ fontWeight: 700, color: log.color }}>{log.agent}</span>
                <span style={{ fontSize: '10px', color: 'var(--text-dim)' }}>[{log.time}] • Vote: <strong style={{ color: 'var(--accent-success)' }}>{log.vote}</strong></span>
              </div>
              <div style={{ color: 'var(--text-muted)' }}>{log.message}</div>
            </div>
          ))}

          {isDeliberating && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--accent-info)', fontSize: '12px', padding: '6px' }}>
              <span className="step-dot current" style={{ width: '6px', height: '6px', background: 'var(--accent-info)', borderRadius: '50%' }} />
              <span>Agents reaching mathematical consensus on blockchain evidence...</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
