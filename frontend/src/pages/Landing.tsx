import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import Logo from "../components/Logo";

/** The first page: two doors, one for the customer (a WhatsApp conversation) and one for the jeweller (the dashboard). */
export default function Landing() {
  return (
    <main className="landing">
      <div className="landing-glow" aria-hidden="true" />
      <header className="landing-brand" role="img" aria-label="Qirat">
        {/* the logo is the Q; only "irat" is typed beside it */}
        <span className="crest" aria-hidden="true"><Logo /></span>
        <span className="landing-name" aria-hidden="true">irat</span>
      </header>

      <section className="landing-hero">
        <h1>Custom jewellery, quoted in minutes</h1>
      </section>

      <div className="landing-cards">
        <Link to="/chat" className="portal portal-chat" aria-label="Open the customer chat on WhatsApp">
          <span className="portal-icon" aria-hidden="true"><Icon name="chat" /></span>
          <h2>Chat on WhatsApp</h2>
          <p>The customer's view.</p>
          <span className="portal-cta">Open the chat <Icon name="arrow" /></span>
        </Link>

        <Link to="/jeweller" className="portal portal-crm" aria-label="Open the jeweller dashboard">
          <span className="portal-icon" aria-hidden="true"><Icon name="grid" /></span>
          <h2>Jeweller dashboard</h2>
          <p>Approve quotes and set the gold rate.</p>
          <span className="portal-cta">Open the dashboard <Icon name="arrow" /></span>
        </Link>
      </div>
    </main>
  );
}
