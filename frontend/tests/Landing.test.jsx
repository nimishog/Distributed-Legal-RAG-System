import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import ShardRing from '../src/components/landing/ShardRing';
import PipelineDiagram from '../src/components/landing/PipelineDiagram';

const reachable = () => screen.getByText('Passages reachable').nextSibling.textContent.replace(/\s/g, '');

describe('ShardRing demo', () => {
  it('starts with every shard up and every passage reachable', () => {
    render(<ShardRing />);
    expect(reachable()).toBe('12/12');
    expect(screen.getByText('Complete')).toBeInTheDocument();
  });

  it('keeps every passage with one shard down (replication factor 2)', () => {
    render(<ShardRing />);
    fireEvent.click(screen.getByRole('button', { name: /Shard 1 up/ }));
    expect(screen.getByRole('button', { name: /Shard 1 down/ })).toHaveAttribute('aria-pressed', 'true');
    expect(reachable()).toBe('12/12');
    expect(screen.getByText('Complete')).toBeInTheDocument();
  });

  it('flags the result partial once two shards are down', () => {
    render(<ShardRing />);
    fireEvent.click(screen.getByRole('button', { name: /Shard 0 up/ }));
    fireEvent.click(screen.getByRole('button', { name: /Shard 2 up/ }));
    expect(reachable()).toBe('8/12');
    expect(screen.getByText('Partial')).toBeInTheDocument();
  });

  it('recovers when a shard comes back', () => {
    render(<ShardRing />);
    fireEvent.click(screen.getByRole('button', { name: /Shard 0 up/ }));
    fireEvent.click(screen.getByRole('button', { name: /Shard 2 up/ }));
    fireEvent.click(screen.getByRole('button', { name: /Shard 2 down/ }));
    expect(reachable()).toBe('12/12');
  });
});

describe('PipelineDiagram', () => {
  it('describes the whole journey for screen readers', () => {
    render(<PipelineDiagram step={-1} animate={false} />);
    expect(screen.getByRole('img', { name: /three shards in parallel/ })).toBeInTheDocument();
  });

  it('lights the boxes of the current step', () => {
    const { container } = render(<PipelineDiagram step={1} animate={false} />);
    const lit = [...container.querySelectorAll('.pipe-box[data-lit] .pipe-title')].map((t) => t.textContent);
    expect(lit).toEqual(['Router', 'Shard 0', 'Shard 1', 'Shard 2']);
  });
});
