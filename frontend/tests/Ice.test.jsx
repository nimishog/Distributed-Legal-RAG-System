import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act, fireEvent } from '@testing-library/react';
import ChatInterface from '../src/components/ChatInterface';
import IceBar, { IDLE_DELAY_MS, LOCKED_DELAY_MS } from '../src/components/IceBar';

const noop = () => {};

function renderChat(props = {}) {
  return render(
    <ChatInterface messages={[]} isLoading={false} error={null} onSendMessage={noop} onRetry={noop} onDismissError={noop} {...props} />
  );
}

const scene = () => screen.queryByTestId('ice-bar');

describe('IceBar', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('appears only after its delay', () => {
    render(<IceBar active delay={1000} />);
    expect(scene()).toBeNull();
    act(() => vi.advanceTimersByTime(950));
    expect(scene()).toBeNull();
    act(() => vi.advanceTimersByTime(100));
    expect(scene()).toHaveAttribute('data-phase', 'in');
  });

  it('never appears for something shorter than the delay', () => {
    const { rerender } = render(<IceBar active delay={1000} />);
    act(() => vi.advanceTimersByTime(500));
    rerender(<IceBar active={false} delay={1000} />);
    act(() => vi.advanceTimersByTime(3000));
    expect(scene()).toBeNull();
  });

  it('leaves with an exit animation, then unmounts', () => {
    const { rerender } = render(<IceBar active delay={1000} />);
    act(() => vi.advanceTimersByTime(1010));
    rerender(<IceBar active={false} delay={1000} />);
    expect(scene()).toHaveAttribute('data-phase', 'out');
    act(() => vi.advanceTimersByTime(700));
    expect(scene()).toBeNull();
  });

  it('is decorative: hidden from assistive tech', () => {
    render(<IceBar active delay={0} />);
    act(() => vi.advanceTimersByTime(10));
    expect(scene()).toHaveAttribute('aria-hidden', 'true');
  });
});

describe('Chat bar ice', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  const input = () => screen.getByLabelText('Legal question input');

  it('freezes over while the bar sits idle', () => {
    renderChat();
    act(() => vi.advanceTimersByTime(IDLE_DELAY_MS - 100));
    expect(scene()).toBeNull();
    act(() => vi.advanceTimersByTime(200));
    expect(scene()).toBeInTheDocument();
  });

  it('clears when the reader focuses the input, and stays away while they type', () => {
    renderChat();
    act(() => vi.advanceTimersByTime(IDLE_DELAY_MS + 10));
    fireEvent.focus(input());
    expect(scene()).toHaveAttribute('data-phase', 'out');
    act(() => vi.advanceTimersByTime(700));
    fireEvent.change(input(), { target: { value: 'theft' } });
    fireEvent.blur(input());
    act(() => vi.advanceTimersByTime(IDLE_DELAY_MS * 2));
    expect(scene()).toBeNull();
  });

  it('clears when the pointer moves over the bar', () => {
    renderChat();
    act(() => vi.advanceTimersByTime(IDLE_DELAY_MS + 10));
    fireEvent.pointerEnter(input().parentElement);
    expect(scene()).toHaveAttribute('data-phase', 'out');
  });

  it('covers the bar while an answer is in flight, even when hovered', () => {
    renderChat({ isLoading: true });
    fireEvent.pointerEnter(input().parentElement);
    act(() => vi.advanceTimersByTime(LOCKED_DELAY_MS + 10));
    expect(scene()).toHaveAttribute('data-phase', 'in');
  });

  it('covers the bar until a server-given retry wait runs out', () => {
    vi.setSystemTime(new Date('2026-12-19T10:00:00Z'));
    const messages = [
      { id: 'q', role: 'user', content: 'Q' },
      { id: 'a', role: 'assistant', content: 'Error: limit', isError: true, question: 'Q', retryAfter: 5, failedAt: Date.now() },
    ];
    renderChat({ messages });
    fireEvent.focus(input());
    act(() => vi.advanceTimersByTime(LOCKED_DELAY_MS + 10));
    expect(scene()).toBeInTheDocument();
    act(() => vi.advanceTimersByTime(5000));
    expect(scene()).toHaveAttribute('data-phase', 'out');
  });
});
