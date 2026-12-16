# People-First Tech — Engineering Philosophy

Hennegram is part of a broader People-First Tech initiative: building technology that enriches people's lives rather than consumes them.

**Personal by design. Sovereign by default. Independent by architecture.**

The following principles should inform architectural decisions throughout the application.

## Core principles

- **Individual sovereignty:** Users should retain control over their data, identity, privacy, and attention. The application is a service that operates on their behalf, not the owner of their digital lives.
- **Infrastructure independence:** The application should be transferable between cloud providers and self-hosted environments without requiring substantial changes to its implementation.
- **Application independence:** User data should be accessible, exportable, and usable independently of the application that created it. Favor open standards and interoperable data formats.
- **Privacy by architecture:** Wherever practical, enforce privacy through technical guarantees rather than relying exclusively on policies or promises. Collect only the information necessary to provide the service.
- **Aligned incentives:** The application should succeed by providing value to users, not by maximizing engagement, collecting behavioral data, or monetizing attention.
- **Simplicity and efficiency:** Favor understandable, maintainable, secure, and resource-efficient implementations. Minimize operational costs without compromising reliability or user experience.

## Architectural implications

When designing or modifying systems, consider the following:

- **Authentication and identity:** Anchor user data, relationships, and permissions to a stable, provider-independent internal user identifier rather than external auth identifiers. Treat authentication methods and identity providers as replaceable, linkable bindings so accounts can later federate across independent apps with clear user visibility—without forcing a shared identity platform prematurely.
- **Authorization:** Make access to personal data explicit, granular, revocable, and enforced server-side. Sharing data with another person or application should be an intentional action.
- **Data storage:** Use portable data formats and documented schemas. Preserve original user content and meaningful metadata. Support complete export, deletion, backup, and restoration.
- **Infrastructure:** Favor portable runtimes, declarative deployment, external configuration, and replaceable infrastructure dependencies. Cloud-native services are welcome when their benefits justify their adoption, but their use should not unnecessarily prevent migration.
- **Security:** Apply least privilege, secure defaults, encryption, appropriate key management, and established security standards. Do not invent cryptographic or authentication protocols.
- **Application design:** Optimize for meaningful human interactions rather than time spent in the application. Avoid manipulative engagement patterns, unnecessary tracking, and advertising-oriented architecture.
- **Development:** Maintain reproducible development environments, documented interfaces, and behavioral tests that allow development machines, tooling, and application implementations to be replaced.

## Decision-making guidance

These principles are architectural considerations, not requirements to implement every conceivable capability immediately.

Favor the simplest secure implementation that satisfies current requirements while preserving reasonable future flexibility.

Do not introduce distributed identity, decentralized storage, blockchain, custom abstractions, or additional infrastructure merely to demonstrate philosophical alignment.

When a significant architectural decision creates vendor lock-in, compromises user control, or makes future migration difficult, explicitly identify the trade-off and propose reasonable alternatives.

The objective is not independence at any cost. It is to preserve meaningful freedom of choice without sacrificing usability, security, reliability, or development velocity.
