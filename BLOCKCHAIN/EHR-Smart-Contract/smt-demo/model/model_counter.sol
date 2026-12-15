// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
// MODEL (bukan kontrak asli) untuk assert EHR.sol:302, 319, 320 di createRecord().
// Disederhanakan: records[id].id menjadi mapping recordIdOf; tanpa NFT, string, dan pemeriksaan akses.
contract ModelCounter {
    mapping(uint256 => uint256) recordIdOf;
    mapping(bytes32 => uint256[]) patientRecordIds;
    uint256 nextTokenId = 1;
    function createRecord(bytes32 _patientId) public {
        uint256 recordId = nextTokenId;
        nextTokenId++;
        assert(nextTokenId == recordId + 1);
        recordIdOf[recordId] = recordId;
        patientRecordIds[_patientId].push(recordId);
        assert(recordIdOf[recordId] == recordId);
        assert(patientRecordIds[_patientId][patientRecordIds[_patientId].length - 1] == recordId);
    }
}
