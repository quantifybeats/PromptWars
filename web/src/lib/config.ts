// Page config injected by the server as a JSON data block (never inline JS).
export interface PageConfig {
  simulationMode: boolean;
  regionBounds: [[number, number], [number, number]];
  tileUrl: string;
  operatorTokenRequired: boolean;
  pollMs: number;
  autoApproveMaxUnits: number;
  maxLlmCallsPerRequest: number;
}

export function readConfig(): PageConfig {
  const node = document.getElementById("config");
  if (!node?.textContent) throw new Error("page config missing");
  return JSON.parse(node.textContent) as PageConfig;
}
