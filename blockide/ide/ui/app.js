// BlockIDE UI — Top-Level Application Entry Orchestrator (Self-Hosting Dataflow Architecture!)

// @desc Bootstraps the Block-Diagram IDE frontend: creates shared uiState, loads theme & language packs, wires the resizable multi-tab side editor, initializes workspace controls & project picker, and renders the active dataflow graph.
// @entry
// @out booted: boolean - True once all IDE UI subsystems are initialized
// @group App | Bootstrap
// @color orange
// @trigger DOMContentLoaded
async function bootstrapIdeApp() {
  const uiState = createUiState();
  const packCount = await initThemeAndPacks(uiState);
  const editorReady = initSideEditor(uiState);
  const workspaceReady = await initWorkspaceControls(uiState);
  if (uiState.currentGraph) {
    const wireCount = renderGraphPipeline(uiState, uiState.currentGraph.id);
    void wireCount;
  }
  const booted = Boolean(packCount >= 0 && editorReady && workspaceReady);
  return booted;
}

if (typeof window !== "undefined") {
  window.addEventListener("DOMContentLoaded", () => {
    bootstrapIdeApp();
  });
}
