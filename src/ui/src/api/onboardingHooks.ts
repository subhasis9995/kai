import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { get, post } from './client';

export interface OnboardingStatus {
  onboarded: boolean;
}

/** Drives the first-run redirect in `Shell.tsx`: while `onboarded` is false, every route bounces to
 * `/welcome` (PC-38/C-U3). */
export const useOnboardingStatus = () => useQuery({ queryKey: ['onboarding-status'], queryFn: ({ signal }) => get<OnboardingStatus>('/api/onboarding/status', signal) });

export function useCompleteOnboarding() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => post<OnboardingStatus>('/api/onboarding/complete'),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['onboarding-status'] }),
  });
}
