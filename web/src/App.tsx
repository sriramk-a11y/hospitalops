import { useCallback, useEffect, useState } from "react";
import { api, ApiError, messageOf, type User } from "./api";
import { Analyses } from "./Analyses";
import { AnalysisPage } from "./AnalysisPage";

const idFromHash = () => /^#\/analyses\/([\w-]+)$/.exec(window.location.hash)?.[1] ?? null;

export function App() {
  const [user, setUser] = useState<User | null>();
  const [error, setError] = useState("");
  const [id, setId] = useState(idFromHash);

  useEffect(() => {
    const follow = () => setId(idFromHash());
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, []);

  /** Show an error, or the sign-in page when the session has ended. */
  const report = useCallback((problem: unknown): string => {
    if (problem instanceof ApiError && problem.status === 401) setUser(null);
    return messageOf(problem);
  }, []);

  useEffect(() => {
    api.me().then(setUser, (problem: unknown) => {
      setUser(null);
      if (!(problem instanceof ApiError && problem.status === 401)) setError(messageOf(problem));
    });
  }, []);

  if (user === undefined) return <p className="loading">Loading</p>;
  if (user === null) return <SignIn error={error} onSignIn={setUser} />;

  const signOut = async () => {
    await api.signOut().catch(() => undefined);
    window.location.hash = "";
    setUser(null);
  };
  return (
    <>
      <header className="top">
        <a href="#/" className="brand">
          HospitalOps
        </a>
        <span className="who">{user.name}</span>
        <button className="quiet" onClick={signOut}>
          Sign out
        </button>
      </header>
      <main>
        {id ? (
          <AnalysisPage key={id} id={id} user={user} report={report} />
        ) : (
          <Analyses user={user} report={report} />
        )}
      </main>
    </>
  );
}

function SignIn(props: { error: string; onSignIn: (user: User) => void }) {
  const [error, setError] = useState(props.error);
  const signIn = (who: string) =>
    api.signIn(who).then(props.onSignIn, (problem: unknown) => setError(messageOf(problem)));
  return (
    <main className="sign-in">
      <h1>HospitalOps</h1>
      <p>
        Ask a question about hospital operations and get a draft report. A reviewer checks every
        draft against its evidence before it is approved. All data is synthetic.
      </p>
      <div className="roles">
        <button onClick={() => signIn("analyst")}>Sign in as analyst</button>
        <p>Asks questions and downloads approved reports.</p>
        <button onClick={() => signIn("reviewer")}>Sign in as reviewer</button>
        <p>Edits, approves or rejects drafts.</p>
      </div>
      {error && <p role="alert">{error}</p>}
    </main>
  );
}
