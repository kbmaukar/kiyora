(function (root) {
  "use strict";

  function shouldReset(previous, current) {
    return Boolean(previous && current && previous !== current);
  }

  function ownsTurn(chatState, scope, requestId) {
    return (
      chatState.providerScope === scope
      && chatState.active !== null
      && chatState.active.requestId === requestId
      && chatState.requestId === requestId
    );
  }

  function snapshotHistory(state, expectedScope, limit = 12) {
    if (!expectedScope || state.providerScope !== expectedScope) return [];
    return state.messages.slice(-limit).map((item) => ({
      role: item.role,
      content: item.content,
    }));
  }

  function reconcile(state, status, oldModel = "") {
    const currentProvider = status.provider?.id || "qwen-local";
    const currentScope = status.provider_scope || "";
    const previousProvider = state.provider || null;
    const previousScope = state.providerScope || null;
    const explicitLegacyOpenCode = (
      previousProvider === null
      && previousScope === null
      && currentProvider === "opencode"
      && oldModel.startsWith("opencode")
      && Boolean(state.sessionId)
    );
    const changed = Boolean(
      (previousProvider && previousProvider !== currentProvider)
      || shouldReset(previousScope, currentScope)
    );
    const clearUnscoped = Boolean(
      !previousScope
      && (state.messages.length || state.sessionId)
    );
    const preserveLegacySession = (
      explicitLegacyOpenCode
      && !changed
    );
    const preservedSession = preserveLegacySession
      ? state.sessionId
      : null;
    if (changed || clearUnscoped) {
      state.messages = [];
      state.sessionId = preservedSession;
      state.active = null;
      state.requestId = null;
    }
    state.provider = currentProvider;
    state.providerScope = currentScope;
    return {
      provider: currentProvider,
      providerScope: currentScope,
      reset: changed,
      clearMessages: clearUnscoped,
      preserveLegacySession,
      sessionId: preservedSession,
    };
  }

  root.KiyoraChatScope = Object.freeze({
    shouldReset,
    ownsTurn,
    reconcile,
    snapshotHistory,
  });
}(typeof window === "undefined" ? globalThis : window));
