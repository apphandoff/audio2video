import { GripVertical } from 'lucide-react';
import * as ResizablePrimitive from 'react-resizable-panels';

import { cn } from '@/lib/utils';

const ResizablePanelGroup = ({
  className,
  ...props
}) => (
  <ResizablePrimitive.Group
    data-slot="resizable-panel-group"
    className={cn('ui-resizable-panel-group', className)}
    {...props}
  />
);

const ResizablePanel = ResizablePrimitive.Panel

const ResizableHandle = ({
  withHandle,
  className,
  ...props
}) => (
  <ResizablePrimitive.Separator
    data-slot="resizable-handle"
    className={cn('ui-resizable-handle', className)}
    {...props}
  >
    {withHandle && (
      <div data-slot="resizable-grip" className="ui-resizable-grip">
        <GripVertical aria-hidden="true" />
      </div>
    )}
  </ResizablePrimitive.Separator>
);

export { ResizablePanelGroup, ResizablePanel, ResizableHandle };
