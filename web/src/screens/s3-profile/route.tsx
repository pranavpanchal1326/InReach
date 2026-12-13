/** The route component: reads `$personId` from the path and nothing else. */

import { useParams } from '@tanstack/react-router';
import { ProfileScreen } from './ProfileScreen';

export function PersonRoute(): React.ReactNode {
  const { personId } = useParams({ from: '/person/$personId' });
  return <ProfileScreen personId={personId} />;
}
