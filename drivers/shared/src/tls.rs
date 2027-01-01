//! What is asked of a server's certificate, and why it does not do.

use std::io;
use std::sync::Arc;

use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::{self, CryptoProvider};
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{
    CertificateError, ClientConfig, DigitallySignedStruct, RootCertStore, SignatureScheme,
};

/// How a line is encrypted: to a server whose certificate this computer trusts and
/// that is of the name it was asked by, or to any.
pub fn config(verified: bool) -> Result<ClientConfig, String> {
    let provider = Arc::new(crypto::aws_lc_rs::default_provider());
    let config = ClientConfig::builder_with_provider(provider.clone())
        .with_safe_default_protocol_versions()
        .map_err(|error| error.to_string())?;
    if !verified {
        return Ok(config
            .dangerous()
            .with_custom_certificate_verifier(Arc::new(Any(provider)))
            .with_no_client_auth());
    }
    let mut roots = RootCertStore::empty();
    roots.add_parsable_certificates(rustls_native_certs::load_native_certs().certs);
    if roots.is_empty() {
        return Err("This computer has no list of the authorities it trusts.".into());
    }
    Ok(config.with_root_certificates(roots).with_no_client_auth())
}

/// Why a line could not be encrypted, for a person.
pub fn why(error: &io::Error) -> String {
    let of = error.get_ref().and_then(|error| error.downcast_ref());
    let Some(rustls::Error::InvalidCertificate(why)) = of else {
        return format!("The connection could not be encrypted: {error}");
    };
    let why = match why {
        CertificateError::UnknownIssuer => {
            "Its certificate is signed by nobody this computer trusts."
        }
        CertificateError::NotValidForName | CertificateError::NotValidForNameContext { .. } => {
            "Its certificate is of another server."
        }
        CertificateError::Expired | CertificateError::ExpiredContext { .. } => {
            "Its certificate has expired."
        }
        // one a server was given by `openssl req -x509` vouches for itself
        CertificateError::Other(why) if format!("{why:?}").contains("CaUsedAsEndEntity") => {
            "Its certificate is signed by itself, and by nobody this computer trusts."
        }
        _ => return format!("The server's certificate does not do: {error}"),
    };
    format!("{why} Set TLS to Encrypt if you trust the server all the same.")
}

/// Takes the certificate of any server: the line is encrypted, and who is at its
/// end is not known.
#[derive(Debug)]
struct Any(Arc<CryptoProvider>);

impl ServerCertVerifier for Any {
    fn verify_server_cert(
        &self,
        _: &CertificateDer<'_>,
        _: &[CertificateDer<'_>],
        _: &ServerName<'_>,
        _: &[u8],
        _: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        Ok(ServerCertVerified::assertion())
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        crypto::verify_tls12_signature(
            message,
            cert,
            dss,
            &self.0.signature_verification_algorithms,
        )
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        crypto::verify_tls13_signature(
            message,
            cert,
            dss,
            &self.0.signature_verification_algorithms,
        )
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.0.signature_verification_algorithms.supported_schemes()
    }
}
