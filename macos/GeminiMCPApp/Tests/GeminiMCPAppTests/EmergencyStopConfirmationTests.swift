import Foundation
import XCTest
@testable import GeminiMCPCore

final class EmergencyStopConfirmationTests: XCTestCase {
    private let confirmed: [String: Any] = [
        "ok": true, "emergency_stopped": true, "local_stopped": true,
        "durable_confirmed": true, "local_stop_handlers_completed": true,
        "restart_safe": true, "retry_stop_before_restart": false,
        "in_progress": false, "audit_confirmed": true,
        "durable_outcomes": ["oauth_revoke": "confirmed", "remote_close": "not_required"],
        "released": 0, "canceled": 0
    ]

    private func decode(_ payload: [String: Any]) throws -> EmergencyStopResponse {
        try JSONDecoder().decode(EmergencyStopResponse.self, from: JSONSerialization.data(withJSONObject: payload))
    }

    func testCompleteDurableReceiptConfirmsStop() throws {
        XCTAssertTrue(try decode(confirmed).confirmsDurableStop)
    }

    func testMissingOrContradictoryFlagsNeverConfirm() throws {
        for key in ["ok", "emergency_stopped", "local_stopped", "durable_confirmed",
                    "local_stop_handlers_completed", "restart_safe", "retry_stop_before_restart",
                    "in_progress", "audit_confirmed"] {
            var incomplete = confirmed
            incomplete.removeValue(forKey: key)
            if let receipt = try? decode(incomplete) {
                XCTAssertFalse(receipt.confirmsDurableStop, "Missing: \(key)")
            }
            var contradictory = confirmed
            contradictory[key] = !(confirmed[key] as! Bool)
            XCTAssertFalse(try decode(contradictory).confirmsDurableStop, "Contradiction: \(key)")
        }
    }

    func testDurableOutcomesMustBeExplicitAndComplete() throws {
        for outcomes in [[:], ["oauth_revoke": "confirmed"],
                         ["oauth_revoke": "confirmed", "remote_close": "failed"],
                         ["oauth_revoke": "pending", "remote_close": "not_required"]] as [[String: String]] {
            var incomplete = confirmed
            incomplete["durable_outcomes"] = outcomes
            XCTAssertFalse(try decode(incomplete).confirmsDurableStop)
        }
        var missing = confirmed
        missing.removeValue(forKey: "durable_outcomes")
        XCTAssertFalse(try decode(missing).confirmsDurableStop)
    }

    func testLegacyReceiptAndMalformedDurabilityNeverConfirm() throws {
        let legacy: [String: Any] = ["ok": true, "emergency_stopped": true, "released": 0, "canceled": 0]
        XCTAssertFalse(try decode(legacy).confirmsDurableStop)
        var malformed = confirmed
        malformed["durable_confirmed"] = "true"
        XCTAssertThrowsError(try decode(malformed))
    }
}
