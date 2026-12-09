import { API_URL } from '../api/axios_client';

// Documentation lives in the repository. Override with VITE_REPO_URL when the
// repo moves (or is a fork).
export const REPO_URL = (
  import.meta.env.VITE_REPO_URL || 'https://github.com/nimishog/Distributed-Legal-RAG-System'
).replace(/\/$/, '');

const doc = (path) => `${REPO_URL}/blob/main/${path}`;

export const LINKS = {
  about: doc('README.md'),
  architecture: doc('README.md#architecture'),
  protocol: doc('README.md#protocol'),
  configuration: doc('README.md#configuration-gateway'),
  retrieval: doc('docs/RETRIEVAL_EXPERIMENTS.md'),
  benchmarks: doc('docs/BENCHMARKS.md'),
  deployment: doc('docs/AWS_SERVERLESS.md'),
  monitoring: doc('GRAFANA_DASHBOARD.md'),
  // FastAPI's interactive OpenAPI page on the gateway itself.
  apiReference: `${API_URL.replace(/\/$/, '')}/docs`,
  dataset: 'https://huggingface.co/datasets/isaacus/legal-rag-bench',
  repo: REPO_URL,
};

// Grouped for the chat sidebar and the landing page footer.
export const DOC_SECTIONS = [
  {
    title: 'Documentation',
    items: [
      { label: 'About Juris Core', href: LINKS.about, icon: 'book' },
      { label: 'Architecture', href: LINKS.architecture, icon: 'layers' },
      { label: 'Wire protocol', href: LINKS.protocol, icon: 'code' },
      { label: 'API reference', href: LINKS.apiReference, icon: 'fileText' },
    ],
  },
  {
    title: 'Engineering',
    items: [
      { label: 'Retrieval quality', href: LINKS.retrieval, icon: 'search' },
      { label: 'Benchmarks', href: LINKS.benchmarks, icon: 'gauge' },
      { label: 'Serverless deployment', href: LINKS.deployment, icon: 'cloud' },
      { label: 'Monitoring', href: LINKS.monitoring, icon: 'activity' },
    ],
  },
  {
    title: 'Resources',
    items: [
      { label: 'Dataset', href: LINKS.dataset, icon: 'database' },
      { label: 'Source code', href: LINKS.repo, icon: 'github' },
    ],
  },
];
