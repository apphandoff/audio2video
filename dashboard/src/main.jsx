import { Component, StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/dm-sans';
import '@fontsource-variable/space-grotesk';
import './index.css';
import App from './App.jsx';
import { Alert, AlertDescription, AlertTitle, Button, Card, CardContent, Toaster } from './components/ui';

// Audio2Video is intentionally a dark-first workspace. The semantic theme
// tokens already contain the dark palette; apply that mode before React paints
// so the shell never flashes or settles into the light fallback.
document.documentElement.classList.add('dark');

class RenderErrorBoundary extends Component {
  state = { error: null };

  static getDerivedStateFromError(error) {
    return { error };
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <main className="min-h-screen bg-background p-6 text-foreground">
        <Card className="mx-auto mt-12 max-w-2xl">
          <CardContent className="grid gap-4 p-6">
            <Alert variant="destructive">
              <AlertTitle>The session view could not render</AlertTitle>
              <AlertDescription>{this.state.error?.message || 'Unexpected render error.'}</AlertDescription>
            </Alert>
            <Button onClick={() => window.location.reload()}>Reload workspace</Button>
          </CardContent>
        </Card>
      </main>
    );
  }
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <RenderErrorBoundary><App /></RenderErrorBoundary>
    <Toaster position="bottom-right" />
  </StrictMode>,
);


