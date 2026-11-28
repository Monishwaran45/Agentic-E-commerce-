import React, { useState, useEffect, useCallback, useRef, Suspense, lazy, Fragment } from 'react';
import {
  ShoppingBag,
  Library,
  Sparkles,
  Mic,
  Scale,
  Clock,
  Database,
  ShieldCheck,
  Store,
  Users,
  Smartphone,
  Bug,
} from 'lucide-react';
import Header from './components/Header';
import CatalogSidebar from './components/CatalogSidebar';
import ChatPanel from './components/ChatPanel';
import PurchaseSummaryPanel from './components/PurchaseSummaryPanel';
import ToastNotification from './components/ToastNotification';

const AuditLogPanel = lazy(() => import('./components/AuditLogPanel'));
const CatalogPanel = lazy(() => import('./components/CatalogPanel'));
const RecoveryPayPage = lazy(() => import('./components/RecoveryPayPage'));
const VasoolConsole = lazy(() => import('./components/VasoolConsole'));
const MultiAgentWarRoom = lazy(() => import('./components/MultiAgentWarRoom'));
const OmnichannelPhoneSimulator = lazy(() => import('./components/OmnichannelPhoneSimulator'));
const RedTeamSecuritySandbox = lazy(() => import('./components/RedTeamSecuritySandbox'));

function ViewLoader() {
  return (
    <div style={{ height: '100%', minHeight: '300px', display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--bg-primary)' }}>
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '12px', color: 'var(--text-muted)' }}>
        <div className="animate-spin" style={{ width: '28px', height: '28px', borderRadius: '50%', border: '3px solid var(--border-subtle)', borderTopColor: 'var(--accent-uber-blue)' }} />
        <span style={{ fontSize: '13px' }}>Loading workspace...</span>
      </div>
    </div>
  );
}

import {
  sendChatMessage,
  checkBackendHealth,
  getCatalog,
  sendChatConsent,
  getChatHistory,
  deleteChatHistory,
  getChatSessions,
  getAuditLogs,
  clearAuditLogs,
  setStoredRole,
  sendRecommendationFeedback,
} from './services/api';
import { catalogData } from './services/catalogStore';

const ROLE_TABS = {
  shopper: [
    { id: 'shopping', label: 'Assistant', icon: ShoppingBag, group: 'Store' },
    { id: 'catalog', label: 'Catalog', icon: Library, group: 'Store' },
  ],
  merchant: [
    { id: 'shopping', label: 'Assistant', icon: ShoppingBag, group: 'Store' },
    { id: 'catalog', label: 'Inventory', icon: Library, group: 'Store' },
    { id: 'guardrails', label: 'Guardrails', icon: ShieldCheck, group: 'Operations' },
  ],
  dispute_analyst: [
    { id: 'disputes', label: 'Disputes', icon: Scale, group: 'Operations' },
    { id: 'war_room', label: 'Agent Consensus', icon: Users, group: 'Operations' },
    { id: 'guardrails', label: 'Security', icon: ShieldCheck, group: 'Operations' },
  ],
  admin: [
    { id: 'shopping', label: 'Assistant', icon: ShoppingBag, group: 'Store' },
    { id: 'catalog', label: 'Inventory', icon: Library, group: 'Store' },
    { id: 'recovery', label: 'Recovery', icon: Sparkles, group: 'Operations' },
    { id: 'disputes', label: 'Disputes', icon: Scale, group: 'Operations' },
    { id: 'approvals', label: 'Approvals', icon: Clock, group: 'Operations' },
    { id: 'omnichannel', label: 'Messaging', icon: Smartphone, group: 'Operations' },
    { id: 'war_room', label: 'Agent Consensus', icon: Users, group: 'Operations' },
    { id: 'ledger', label: 'Ledger', icon: Database, group: 'Trust & Safety' },
    { id: 'red_team', label: 'Red Team', icon: Bug, group: 'Trust & Safety' },
    { id: 'guardrails', label: 'Security', icon: ShieldCheck, group: 'Trust & Safety' },
  ],
};

const ROLE_LABELS = { shopper: 'Shopper', merchant: 'Merchant', dispute_analyst: 'Dispute analyst', admin: 'Admin' };

// One shape for assistant messages, whether they arrive live or from saved history.
function toAssistantMessage(data, id) {
  const recommendations = data.recommendations || [];
  const products = data.products || [];
  return {
    id,
    sender: 'assistant',
    text: data.reply ?? data.text ?? '',
    products,
    comparison: data.comparison || [],
    blocked: data.type === 'blocked',
    recommendations,
    guide: data.guide || null,
    considered: data.considered || 0,
    rec_id: data.rec_id || null,
    clarify: data.clarify || null,
    followups: data.followups || [],
    context: data.context || [],
    agentActivity: recommendations.length > 0
      ? `Shortlisted ${recommendations.length} picks for your needs`
      : products.length > 1 ? `Found ${products.length} products` : null,
  };
}

function hydrateMessages(rawMessages) {
  if (!Array.isArray(rawMessages)) return [];
  return rawMessages.map((m, idx) => {
    const id = m.id || idx + 10;
    const content = m.content || m.text || '';
    if (m.role === 'user' || m.sender === 'user') {
      return { id, sender: 'user', text: content };
    }
    // Assistant turns are saved as JSON (text + cards + chips) by the server.
    if (typeof content === 'string' && content.startsWith('{"__v"')) {
      try {
        return toAssistantMessage(JSON.parse(content), id);
      } catch { /* fall through to plain text */ }
    }
    return toAssistantMessage({ reply: content, products: m.products, comparison: m.comparison }, id);
  });
}

// Session ids double as the key to a chat's history, so they must be unguessable.
function newSessionId() {
  return `sess_${globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}${Math.random().toString(36).slice(2)}`}`;
}

function readPref(key, fallback) {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

function firstTabFor(role) {
  return (ROLE_TABS[role] || ROLE_TABS.shopper)[0].id;
}

// Route-level switch kept separate from the workspace so that every hook in
// Workspace runs unconditionally (Rules of Hooks).
export default function App() {
  const currentPath = typeof window !== 'undefined' ? window.location.pathname : '';
  if (currentPath.startsWith('/pay/')) {
    const payToken = currentPath.split('/pay/')[1]?.split('/')[0] || '';
    return (
      <Suspense fallback={<ViewLoader />}>
        <RecoveryPayPage payToken={payToken} />
      </Suspense>
    );
  }
  return <Workspace currentPath={currentPath} />;
}

function Workspace({ currentPath }) {
  // Enterprise RBAC Role Management
  const [userRole, setUserRole] = useState(() => {
    // ?role=merchant in a link wins; then the saved choice; new visitors are shoppers.
    let fromUrl = null;
    try {
      fromUrl = new URLSearchParams(window.location.search).get('role');
    } catch { /* no URL access */ }
    const wanted = fromUrl || readPref('user_role_pref', 'shopper');
    return ROLE_TABS[wanted] ? wanted : 'shopper';
  });

  // Dynamic active tab in unified workspace — always one the role can see
  const [activeTab, setActiveTab] = useState(() => {
    const wanted = currentPath === '/console' || currentPath.startsWith('/console/') ? 'recovery' : 'shopping';
    const allowed = (ROLE_TABS[userRole] || []).map((t) => t.id);
    return allowed.includes(wanted) ? wanted : firstTabFor(userRole);
  });

  const [theme, setTheme] = useState(() => readPref('theme_pref', 'dark'));

  const [backendConnected, setBackendConnected] = useState(false);
  const [auditOpen, setAuditOpen] = useState(false);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [voiceLang, setVoiceLang] = useState('en-IN');
  const [catalogProducts, setCatalogProducts] = useState([]);

  const [sessionId, setSessionId] = useState(
    () => readPref('active_session_id', null) || newSessionId()
  );
  const [sessions, setSessions] = useState([]);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => window.innerWidth < 768);

  const [selectedProduct, setSelectedProduct] = useState(null);
  const [selectedQty, setSelectedQty] = useState(1);
  const [activeStep, setActiveStep] = useState(1);
  const [mobileSummaryOpen, setMobileSummaryOpen] = useState(false);

  const [showConsentPrompt, setShowConsentPrompt] = useState(false);
  // null = not asked yet, true/false = the user's stored answer
  const [consentGiven, setConsentGiven] = useState(() => {
    const v = readPref('chat_consent_pref', null);
    return v === 'true' ? true : v === 'false' ? false : null;
  });

  const handleRoleChange = (newRole) => {
    setUserRole(newRole);
    setStoredRole(newRole);
    const validTabs = (ROLE_TABS[newRole] || []).map((t) => t.id);
    if (!validTabs.includes(activeTab)) {
      setActiveTab(validTabs[0] || 'shopping');
    }
  };

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem('theme_pref', theme); } catch { /* storage unavailable */ }
  }, [theme]);

  useEffect(() => {
    if (sessionId) {
      try { localStorage.setItem('active_session_id', sessionId); } catch { /* storage unavailable */ }
    }
  }, [sessionId]);

  const toggleTheme = () => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  };

  const DEFAULT_WELCOME_MESSAGE = {
    id: 1,
    sender: 'assistant',
    text: `Hello! How can I help you today? Feel free to ask about products in our catalog or start a purchase.`,
    products: [],
  };

  const [messages, setMessages] = useState([DEFAULT_WELCOME_MESSAGE]);

  const [auditLogs, setAuditLogs] = useState([
    {
      id: 100,
      timestamp: new Date().toISOString(),
      action: 'system_init',
      sku: 'N/A',
      amount: 0,
      reasoning: 'Guardrail Engine & Neon DB initialized. Spend cap limit active at ₹10,000.',
      spend_cap_check: 'PASSED',
      result: 'SUCCESS',
    },
  ]);

  const refreshSessionsList = useCallback(async () => {
    const res = await getChatSessions();
    if (res && res.sessions) {
      setSessions(res.sessions);
    }
  }, []);

  const refreshAuditLogs = useCallback(async () => {
    const logs = await getAuditLogs(sessionId);
    if (logs && Array.isArray(logs)) {
      setAuditLogs(logs);
    }
  }, [sessionId]);

  useEffect(() => {
    let mounted = true;
    checkBackendHealth().then((res) => {
      if (mounted) setBackendConnected(res.online);
    });
    getCatalog().then((cat) => {
      if (mounted && Array.isArray(cat) && cat.length > 0) {
        setCatalogProducts(cat);
      }
    });
    refreshSessionsList();
    return () => {
      mounted = false;
    };
  }, [refreshSessionsList]);

  // Restore the conversation for the active session (survives reloads and
  // switching back to an earlier session).
  useEffect(() => {
    let cancelled = false;
    getChatHistory(sessionId).then((data) => {
      if (cancelled) return;
      const restored = hydrateMessages(data?.messages);
      setMessages(restored.length > 0 ? restored : [DEFAULT_WELCOME_MESSAGE]);
    });
    return () => {
      cancelled = true;
    };
    // DEFAULT_WELCOME_MESSAGE is a constant literal; only the session matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId]);

  // A voice turn has already been answered by /voice/turn — just record it in
  // the transcript (no second agent call).
  const handleVoiceTurnLogged = (spokenText, replyText, products = []) => {
    const now = Date.now();
    setMessages((prev) => [
      ...prev,
      { id: now, sender: 'user', text: spokenText },
      {
        id: now + 1,
        sender: 'assistant',
        text: replyText || '',
        products: Array.isArray(products) ? products : [],
        comparison: [],
        blocked: false,
        agentActivity: products?.length > 0 ? `Vyora voice: found ${products.length} products` : null,
      },
    ]);
  };

  const activeSessionRef = useRef(sessionId);
  activeSessionRef.current = sessionId;

  const handleSendMessage = async (text) => {
    // Ask once for chat-history consent, at the moment it becomes relevant.
    if (consentGiven === null) setShowConsentPrompt(true);
    const userMsg = { id: Date.now(), sender: 'user', text };
    setMessages((prev) => [...prev, userMsg]);

    const sentFrom = sessionId;
    const res = await sendChatMessage(text, sentFrom, consentGiven);
    // The shopper switched conversations while we waited: drop the stale reply.
    if (activeSessionRef.current !== sentFrom) return;
    if (res && res.data) {
      const assistantMsg = toAssistantMessage(res.data, Date.now() + 1);
      setMessages((prev) => [...prev, assistantMsg]);
      // "I'll take the cheaper one" -> the agent resolved it to an exact product: open checkout.
      if (res.data.type === 'selection' && res.data.products?.[0]) {
        handleSelectProduct(res.data.products[0]);
        setMobileSummaryOpen(true);
      }
      if (res.data.auditEntry) {
        setAuditLogs((prev) => [res.data.auditEntry, ...prev]);
      }
    }
    refreshSessionsList();
  };

  const handleSelectProduct = (product, qty = 1) => {
    setSelectedProduct(product);
    setSelectedQty(Math.max(1, Number(qty) || 1));
    setActiveStep(2);
  };

  const handleResetSelection = () => {
    setSelectedProduct(null);
    setSelectedQty(1);
    setActiveStep(1);
  };

  const handleStockVerified = () => setActiveStep(3);
  const handleOrderCreated = () => setActiveStep(4);
  const handleOrderSuccess = () => {
    setActiveStep(5);
    refreshAuditLogs();
    // Strongest reward for the recommender: the shopper actually bought it.
    if (selectedProduct?.sku) {
      sendRecommendationFeedback({ sessionId, signal: 'purchase', sku: selectedProduct.sku });
    }
  };

  const handleNewChat = () => {
    const newId = newSessionId();
    setSessionId(newId);
    setMessages([DEFAULT_WELCOME_MESSAGE]);
    setSelectedProduct(null);
    setActiveStep(1);
  };

  const handleClearLogs = async () => {
    await clearAuditLogs();
    setAuditLogs([]);
  };

  const handleClearChatHistory = async () => {
    await deleteChatHistory(sessionId);
    setMessages([DEFAULT_WELCOME_MESSAGE]);
    refreshSessionsList();
  };

  const handleAuditLogged = (entry) => {
    setAuditLogs((prev) => [entry, ...prev]);
  };

  const handleConsentChoice = async (consented) => {
    setConsentGiven(consented);
    try { localStorage.setItem('chat_consent_pref', String(consented)); } catch { /* storage unavailable */ }
    setShowConsentPrompt(false);
    await sendChatConsent(sessionId, consented);
  };

  const blockedCount = auditLogs.filter((l) => l.result === 'BLOCKED').length;
  const currentSpend = selectedProduct ? (selectedProduct.price || 0) * selectedQty : 0;
  const availableTabs = ROLE_TABS[userRole] || ROLE_TABS.shopper;

  return (
    <div className="app-container" data-theme={theme} style={{ height: '100vh', display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
      {/* Top Header with Role-Based Access Control Switcher */}
      <Header
        theme={theme}
        onToggleTheme={toggleTheme}
        backendConnected={backendConnected}
        spendCap={10000}
        currentSpend={currentSpend}
        auditOpen={auditOpen}
        onToggleAudit={() => {
          if (!auditOpen) refreshAuditLogs();
          setAuditOpen(!auditOpen);
        }}
        catalogOpen={catalogOpen}
        onToggleCatalog={() => setCatalogOpen(!catalogOpen)}
        blockedCount={blockedCount}
        onClearChatHistory={handleClearChatHistory}
        sidebarCollapsed={sidebarCollapsed}
        onToggleSidebar={() => setSidebarCollapsed(!sidebarCollapsed)}
        mobileSummaryOpen={mobileSummaryOpen}
        onToggleMobileSummary={() => setMobileSummaryOpen(!mobileSummaryOpen)}
        hasSelectedItem={!!selectedProduct}
        userRole={userRole}
        onChangeRole={handleRoleChange}
      />

      {/* Role-Based Workspace Navigation Bar */}
      <nav className="workspace-nav">
        <div className="workspace-nav-tabs" role="tablist" aria-label="Workspace sections">
          {availableTabs.map((tab, i) => {
            const Icon = tab.icon;
            const isActive = activeTab === tab.id;
            const newGroup = i > 0 && availableTabs[i - 1].group !== tab.group;
            return (
              <Fragment key={tab.id}>
                {newGroup && <span className="workspace-nav-divider" aria-hidden="true" />}
                <button
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  title={tab.group}
                  className={`workspace-nav-tab${isActive ? ' active' : ''}`}
                  onClick={() => setActiveTab(tab.id)}
                >
                  <Icon size={15} />
                  <span>{tab.label}</span>
                </button>
              </Fragment>
            );
          })}
        </div>
        <div className="workspace-nav-role">
          <span className="workspace-nav-role-dot" />
          <span>{ROLE_LABELS[userRole] || userRole} view</span>
        </div>
      </nav>

      {/* Dynamic Unified Workspace Content (Single Application Shell) */}
      <div style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
        {/* TAB 1: SHOPPING ASSISTANT (3-Column Layout with Gnani Voice) */}
        {activeTab === 'shopping' && (
          <div className="app-main-layout" style={{ flex: 1, display: 'flex', overflow: 'hidden' }}>
            {/* Left Column: Interactive Product Catalog Sidebar */}
            <CatalogSidebar
              products={catalogProducts.length > 0 ? catalogProducts : catalogData}
              selectedProduct={selectedProduct}
              onSelectProduct={handleSelectProduct}
              onAskAgent={handleSendMessage}
              collapsed={sidebarCollapsed}
              onToggleCollapse={() => setSidebarCollapsed(!sidebarCollapsed)}
              onOpenFullCatalog={() => setActiveTab('catalog')}
              onNewChat={handleNewChat}
            />

            {/* Center Column: Conversation & Product Discovery */}
            <div className="chat-discovery-column" style={{ flex: 1, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
              <ChatPanel
                messages={messages}
                activeStep={activeStep}
                onSendMessage={handleSendMessage}
                onSelectProduct={handleSelectProduct}
                onAuditLogged={handleAuditLogged}
                showConsentPrompt={showConsentPrompt}
                onConsentChoice={handleConsentChoice}
                activeVoiceLang={voiceLang}
                onLanguageChange={setVoiceLang}
                selectedProduct={selectedProduct}
                onOrderSuccess={handleOrderSuccess}
                sessionId={sessionId}
                onVoiceTurn={handleVoiceTurnLogged}
              />
            </div>

            {/* Right Column: Checkout Sheet Panel */}
            <div className={`purchase-summary-column ${selectedProduct ? 'has-selected-item' : ''} ${mobileSummaryOpen ? 'mobile-open' : ''}`}>
              {selectedProduct && (
                <PurchaseSummaryPanel
                  key={selectedProduct?.sku || 'empty-purchase'}
                  selectedProduct={selectedProduct}
                  quantity={selectedQty}
                  onQtyChange={setSelectedQty}
                  onResetSelection={handleResetSelection}
                  onStockVerified={handleStockVerified}
                  onOrderCreated={handleOrderCreated}
                  onOrderSuccess={handleOrderSuccess}
                  sessionId={sessionId}
                />
              )}
            </div>

            {/* Mobile Backdrop Overlays */}
            {!sidebarCollapsed && (
              <div className="mobile-overlay-backdrop sidebar-backdrop" onClick={() => setSidebarCollapsed(true)} />
            )}
            {mobileSummaryOpen && (
              <div className="mobile-overlay-backdrop summary-backdrop" onClick={() => setMobileSummaryOpen(false)} />
            )}
          </div>
        )}

        {/* TAB 2: FULL CATALOG BROWSER & INVENTORY */}
        {activeTab === 'catalog' && (
          <div className="workspace-tab-body flush">
            <Suspense fallback={<ViewLoader />}>
              <CatalogPanel
                inline
                open={true}
                onClose={() => setActiveTab('shopping')}
                products={catalogProducts.length > 0 ? catalogProducts : catalogData}
                onSelectProduct={(item) => {
                  handleSelectProduct(item);
                  setActiveTab('shopping');
                }}
                onAskAgent={(prompt) => {
                  setActiveTab('shopping');
                  handleSendMessage(prompt);
                }}
              />
            </Suspense>
          </div>
        )}

        {/* TAB 3: VASOOL AUTONOMOUS RECOVERY (Multi-Agent Orchestrator) */}
        {activeTab === 'recovery' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <VasoolConsole hideHeader={true} defaultTab="cases" onBackToStorefront={() => setActiveTab('shopping')} />
            </Suspense>
          </div>
        )}

        {/* TAB 4: GNANI VOICE TERMINAL & BRIEFINGS */}
        {activeTab === 'voice_ops' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <VasoolConsole hideHeader={true} defaultTab="briefing" onBackToStorefront={() => setActiveTab('shopping')} />
            </Suspense>
          </div>
        )}

        {/* TAB 5: PAYPAL DISPUTE CENTER */}
        {activeTab === 'disputes' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <VasoolConsole hideHeader={true} defaultTab="cases" filterDisputesOnly={true} onBackToStorefront={() => setActiveTab('shopping')} />
            </Suspense>
          </div>
        )}

        {/* TAB 6: HUMAN APPROVALS INBOX (HITL Gate with Voice Read-Back) */}
        {activeTab === 'approvals' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <VasoolConsole hideHeader={true} defaultTab="approvals" onBackToStorefront={() => setActiveTab('shopping')} />
            </Suspense>
          </div>
        )}

        {/* TAB 7: CANONICAL CRYPTOGRAPHIC LEDGER */}
        {activeTab === 'ledger' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <VasoolConsole hideHeader={true} defaultTab="ledger" onBackToStorefront={() => setActiveTab('shopping')} />
            </Suspense>
          </div>
        )}

        {/* TAB 8: MULTI-AGENT COLLABORATIVE WAR ROOM */}
        {activeTab === 'war_room' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <MultiAgentWarRoom />
            </Suspense>
          </div>
        )}

        {/* TAB 9: OMNICHANNEL WHATSAPP & SMS SIMULATOR */}
        {activeTab === 'omnichannel' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <OmnichannelPhoneSimulator />
            </Suspense>
          </div>
        )}

        {/* TAB 10: RED-TEAM PENETRATION & SECURITY SANDBOX */}
        {activeTab === 'red_team' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <RedTeamSecuritySandbox />
            </Suspense>
          </div>
        )}

        {/* TAB 11: GUARDRAILS & SECURITY MATRIX */}
        {activeTab === 'guardrails' && (
          <div className="workspace-tab-body">
            <Suspense fallback={<ViewLoader />}>
              <VasoolConsole hideHeader={true} defaultTab="metrics" onBackToStorefront={() => setActiveTab('shopping')} />
            </Suspense>
          </div>
        )}
      </div>

      {/* Floating Audit Drawer if triggered from header */}
      <Suspense fallback={null}>
        {auditOpen && (
          <AuditLogPanel
            open={auditOpen}
            onClose={() => setAuditOpen(false)}
            auditLogs={auditLogs}
            onClearLogs={handleClearLogs}
            spendCap={10000}
          />
        )}
      </Suspense>
      {/* Real-time Enterprise Event Notification Toasts */}
      <ToastNotification />
    </div>
  );
}
