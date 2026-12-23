export interface SourceRef {
  n: number;
  source: string;
  crumb: string;
  score: number;
  text?: string;
}

export interface AskMeta {
  question: string;
  mode: string;
  sources: SourceRef[];
  stream: boolean;
  warning?: string | null;
}

export interface AskDone {
  elapsed_ms: number;
  chars: number;
  generator: string;
}

export interface AskResult {
  question: string;
  mode: string;
  mode_label: string;
  warning?: string | null;
  selected: SourceRef[];
  compare: {
    tfidf: SourceRef[];
    bm25: SourceRef[];
    hybrid: SourceRef[];
  };
  answer: string;
  error?: string;
}
