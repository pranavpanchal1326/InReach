/** The route component: reads `$draftId` from the path and nothing else. */

import { useParams } from '@tanstack/react-router';
import { ReviewScreen } from './ReviewScreen';

export function DraftRoute(): React.ReactNode {
  const { draftId } = useParams({ from: '/draft/$draftId' });
  return <ReviewScreen draftId={draftId} />;
}
