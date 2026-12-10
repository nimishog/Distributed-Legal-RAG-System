import axios from 'axios';

export const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';
export const API_KEY = import.meta.env.VITE_API_KEY || '';

export const apiClient = axios.create({
  baseURL: API_URL,
  timeout: 60000,
  headers: {
    'Content-Type': 'application/json',
    Accept: 'application/json',
    ...(API_KEY && { 'X-API-Key': API_KEY }),
  },
});

apiClient.interceptors.request.use(
  (config) => {
    const requestId = crypto.randomUUID?.() || Math.random().toString(36).substring(7);
    config.headers['X-Request-ID'] = requestId;
    if (API_KEY) {
      config.headers['X-API-Key'] = API_KEY;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response) {
      const status = error.response.status;
      const message = error.response.data?.detail || error.message;

      if (status === 429) {
        console.warn('Rate limited:', message);
      } else if (status === 503) {
        console.warn('Service unavailable:', message);
      } else if (status >= 500) {
        console.error('Server error:', message);
      }
    } else if (error.request) {
      console.error('Network error: No response received');
    } else {
      console.error('Request setup error:', error.message);
    }

    return Promise.reject(error);
  }
);

// Turn an axios error into a readable message. FastAPI validation errors
// (422) return `detail` as an array of objects, which would otherwise render
// as "[object Object]".
export function describeError(err) {
  const detail = err?.response?.data?.detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => d?.msg || JSON.stringify(d)).join('; ');
  }
  if (typeof detail === 'string' && detail) return detail;
  const status = err?.response?.status;
  if (status === 429) return 'Too many requests right now. Please retry in a moment.';
  if (err?.code === 'ECONNABORTED') return 'The request timed out. Please retry.';
  return err?.message || 'Failed to get response';
}

export async function checkHealth() {
  const response = await apiClient.get('/health');
  return response.data;
}

export async function checkSystemHealth() {
  const response = await apiClient.get('/system-health');
  return response.data;
}

export default apiClient;