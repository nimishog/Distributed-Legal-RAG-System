import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import MessageBubble from '../src/components/MessageBubble';

const message = {
  id: 'a1',
  role: 'assistant',
  content: 'Theft needs appropriation [1] and dishonesty [2].',
  citations: [
    { index: 1, source_id: 'a', text: 'first excerpt', score: 0.9, metadata: {} },
    { index: 2, source_id: 'b', text: 'second excerpt', score: 0.8, metadata: {} },
  ],
};

const toggles = () => screen.getAllByRole('button', { name: /excerpt/ });

describe('source excerpts', () => {
  it('each source opens and closes its own excerpt', async () => {
    render(<MessageBubble message={message} index={0} />);
    const [first] = toggles();
    expect(first).toHaveTextContent('Show excerpt');
    expect(first).toHaveAttribute('aria-expanded', 'false');

    fireEvent.click(first);
    expect(screen.getByText('first excerpt')).toBeInTheDocument();
    expect(first).toHaveTextContent('Hide excerpt');
    expect(first).toHaveAttribute('aria-expanded', 'true');

    fireEvent.click(first);
    expect(first).toHaveTextContent('Show excerpt');
    // It folds away, then leaves the page.
    await waitFor(() => expect(screen.queryByText('first excerpt')).not.toBeInTheDocument());
  });

  it('several excerpts can be open at once', () => {
    render(<MessageBubble message={message} index={0} />);
    toggles().forEach((b) => fireEvent.click(b));
    expect(screen.getByText('first excerpt')).toBeInTheDocument();
    expect(screen.getByText('second excerpt')).toBeInTheDocument();
    expect(screen.getByText('Collapse sources')).toBeInTheDocument();
  });

  it('after "Expand all sources", one excerpt can still be hidden on its own', async () => {
    render(<MessageBubble message={message} index={0} />);
    fireEvent.click(screen.getByText('Expand all sources'));
    fireEvent.click(toggles()[1]);
    await waitFor(() => expect(screen.queryByText('second excerpt')).not.toBeInTheDocument());
    expect(screen.getByText('first excerpt')).toBeInTheDocument();
    // Not every excerpt is open any more, so the header offers to expand.
    expect(screen.getByText('Expand all sources')).toBeInTheDocument();
  });

  it('"Collapse sources" closes every excerpt', async () => {
    render(<MessageBubble message={message} index={0} />);
    fireEvent.click(screen.getByText('Expand all sources'));
    fireEvent.click(screen.getByText('Collapse sources'));
    await waitFor(() => {
      expect(screen.queryByText('first excerpt')).not.toBeInTheDocument();
      expect(screen.queryByText('second excerpt')).not.toBeInTheDocument();
    });
  });

  it('a [n] marker opens its source without closing the others', () => {
    render(<MessageBubble message={message} index={0} />);
    fireEvent.click(toggles()[0]);
    fireEvent.click(screen.getByLabelText('Show source 2'));
    expect(screen.getByText('first excerpt')).toBeInTheDocument();
    expect(screen.getByText('second excerpt')).toBeInTheDocument();
  });
});
