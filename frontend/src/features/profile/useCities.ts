import { request } from "../../services/client";
import { useLoad } from "../../app/shared";
/** The server owns the city list, so synthetic and official modes cannot drift from the UI. */
export function useCitiesState() {
  const q = useLoad(() => request<{ cities: string[] }>("/api/cities"), "cities");
  return { cities: q.data?.cities ?? [], loading: !q.data && !q.error, error: q.error, reload: q.reload };
}
export const useCities = () => useCitiesState().cities;
