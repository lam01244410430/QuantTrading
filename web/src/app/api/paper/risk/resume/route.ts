import { paperRiskAction } from "@/lib/paper-risk-action";

export function POST(request: Request) {
  return paperRiskAction(request, "resume");
}
