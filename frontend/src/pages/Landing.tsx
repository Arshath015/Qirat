import { Link } from "react-router-dom";
import Icon from "../components/Icon";

/** The first page: two doors, one for the customer (a WhatsApp conversation) and one for the jeweller (the dashboard). */
export default function Landing() {
  return (
    <main className="landing">
      <div className="landing-glow" aria-hidden="true" />
      <header className="landing-brand">
        <span className="crest" aria-hidden="true"><Icon name="gem" /></span>
        <span className="landing-name">Qirat</span>
        <span className="landing-tag">Jewellers · Dubai</span>
      </header>

      <section className="landing-hero">
        <h1>Custom jewellery, quoted in minutes</h1>
        <p>An AI assistant takes the enquiry on WhatsApp, prices it at today's gold rate, and a jeweller approves every quote before it reaches the customer.</p>
      </section>

      <div className="landing-cards">
        <Link to="/chat" className="portal portal-chat" aria-label="Open the customer chat on WhatsApp">
          <span className="portal-icon" aria-hidden="true"><Icon name="chat" /></span>
          <span className="portal-kicker">For the customer</span>
          <h2>Chat on WhatsApp</h2>
          <p>Describe a piece or send a photo. The customer asks for details, answers a few questions and receives a quote, in English or Arabic.</p>
          <ul>
            <li><Icon name="check" /> Photo and text enquiries</li>
            <li><Icon name="check" /> Stock options or a custom quote</li>
            <li><Icon name="check" /> Quote and PDF in the chat</li>
          </ul>
          <span className="portal-cta">Open the chat <Icon name="arrow" /></span>
        </Link>

        <Link to="/jeweller" className="portal portal-crm" aria-label="Open the jeweller dashboard">
          <span className="portal-icon" aria-hidden="true"><Icon name="grid" /></span>
          <span className="portal-kicker">For the jeweller</span>
          <h2>Jeweller dashboard</h2>
          <p>Review requests, compare the custom estimate with stock pieces, approve what is sent and keep the gold rate current.</p>
          <ul>
            <li><Icon name="check" /> Approval queue and history</li>
            <li><Icon name="check" /> Custom and stock bundles</li>
            <li><Icon name="check" /> Gold rate and audit trail</li>
          </ul>
          <span className="portal-cta">Open the dashboard <Icon name="arrow" /></span>
        </Link>
      </div>

      <footer className="landing-foot">Demo environment · sample stock and prices are illustrative</footer>
    </main>
  );
}
