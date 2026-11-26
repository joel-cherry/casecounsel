import { Suspense } from "react";

import { Chat } from "@/components/Chat";

// The chat reads ?c=<conversation id> from the URL, which needs a Suspense boundary in the App Router.
export default function Home() {
  return (
    <Suspense>
      <Chat />
    </Suspense>
  );
}
