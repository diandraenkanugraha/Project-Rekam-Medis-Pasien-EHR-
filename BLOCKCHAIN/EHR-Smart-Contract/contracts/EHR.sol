// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "@openzeppelin/contracts/token/ERC721/extensions/ERC721URIStorage.sol";

/// @title EHR - Rekam Medis Pasien berbasis Blockchain (PoA) + Tokenisasi ERC-721 (v2)
/// @notice Setiap rekam medis (MedicalRecord) ditokenisasi menjadi 1 NFT ERC-721.
///         tokenId == recordId, pemilik NFT awal == wallet pasien.
///         PERAN (v2):
///         - Authority : regulator. Hanya mendaftarkan pasien/dokter/RS. Tidak membaca & tidak menyetujui rekam medis.
///         - Dokter/RS : mencatat rekam medis & mengubah status SENDIRI (msg.sender), atas izin pasien.
///                       Dokter terafiliasi ke satu RS (hospitalId); akses ke RS berlaku untuk dokternya.
///         - Pasien    : pemilik isi. Memberi/mencabut akses, menunjuk keluarga (hanya baca), memindahkan NFT.
///         - Keluarga  : wallet tanpa peran lain; hanya membaca atas izin pasien.
///         Kepemilikan NFT TIDAK memberi hak baca. Hak baca ditentukan akses pasien (+ RS pembuat sebagai pemegang berkas).
///         Data medis sensitif TIDAK disimpan di sini. Hanya hash, referensi off-chain,
///         status, akses, dan timestamp yang disimpan on-chain.
contract EHR is ERC721URIStorage {
    // =====================================================
    // 1. ENUM
    // =====================================================
    enum Role { NONE, DOCTOR, HOSPITAL }

    // Urutan enum = urutan transisi: ADDED -> DIAGNOSED -> TREATED -> DISCHARGED
    enum RecordStatus { ADDED, DIAGNOSED, TREATED, DISCHARGED }

    // =====================================================
    // 2. STRUCT
    // =====================================================

    // Data pasien on-chain: hanya HASH, bukan data pribadi plaintext
    struct Patient {
        bytes32 id;
        address wallet;
        bytes32 nikHash;
        bytes32 profileHash;
        uint256 registeredAt;
    }

    // Dokter / Rumah Sakit (informasi profesional, bukan data sensitif pasien)
    struct Entity {
        bytes32 id;
        address wallet;
        Role role;
        string nama;
        string nomorIzin;
        string detail;      // spesialisasi (DOCTOR) atau alamat RS (HOSPITAL)
        bool verified;
        uint256 registeredAt;
        bytes32 hospitalId; // DOCTOR: RS yang menaungi. HOSPITAL: 0x0
    }

    struct MedicalRecord {
        uint256 id;
        bytes32 patientId;
        bytes32 doctorId;
        string metadata;     // metadata aman, mis. "Rawat Jalan - Poli Umum"
        bytes32 dataHash;    // HASH(encrypted_data)
        string offChainRef;  // pointer ke penyimpanan off-chain (bukan isi data)
        RecordStatus status; // status terakhir
        uint256 createdAt;
        uint256 updatedAt;
        bytes32 hospitalId;  // RS pemegang berkas (RS pembuat, atau RS yang menaungi dokter pembuat)
    }

    // Tautan keluarga: pasien menunjuk wallet yang boleh MEMBACA. Bisa lewat penunjukan langsung
    // atau permintaan dari wallet lain yang disetujui pasien (pending -> active).
    struct FamilyLink {
        bool active;
        bool pending;
        string relasi;       // keterangan singkat (mis. "Ibu"), bukan data sensitif
        uint256 updatedAt;
    }

    struct StatusChange {
        RecordStatus previousStatus;
        RecordStatus newStatus;
        bytes32 doctorId;
        uint256 timestamp;
    }

    // =====================================================
    // 3. STATE
    // =====================================================
    address public owner;
    // Token ID otomatis (Mint pertama -> 1, kedua -> 2, ...). tokenId == recordId
    uint256 private nextTokenId = 1;

    mapping(address => bool) public isAuthority;

    mapping(bytes32 => Patient) private patients;
    mapping(bytes32 => Entity) private entities;
    mapping(bytes32 => bool) private nikRegistered;       // HMAC(NIK) dari backend (bukan keccak polos)
    mapping(bytes32 => bool) private licenseRegistered;   // keccak256(nomor_izin)

    // wallet -> id (0x0 = belum terdaftar)
    mapping(address => bytes32) public patientIdOf;
    mapping(address => bytes32) public entityIdOf;

    mapping(uint256 => MedicalRecord) private records;
    mapping(uint256 => StatusChange[]) private statusHistory;
    mapping(bytes32 => uint256[]) private patientRecordIds;

    // accessActive[patient_id][target_id] = true jika akses ACTIVE
    mapping(bytes32 => mapping(bytes32 => bool)) private accessActive;

    // familyLinks[patient_id][wallet]
    mapping(bytes32 => mapping(address => FamilyLink)) private familyLinks;

    // =====================================================
    // 4. EVENT (audit trail)
    // =====================================================
    event AuthorityAdded(address indexed authority);
    event AuthorityRemoved(address indexed authority);
    event PatientRegistered(bytes32 indexed patientId, address indexed wallet, address indexed authority, uint256 timestamp);
    event EntityRegistered(bytes32 indexed entityId, address indexed wallet, Role role, address indexed authority, uint256 timestamp);
    event RecordCreated(uint256 indexed recordId, bytes32 indexed patientId, bytes32 indexed doctorId, bytes32 dataHash, uint256 timestamp);
    event RecordStatusUpdated(uint256 indexed recordId, RecordStatus previousStatus, RecordStatus newStatus, bytes32 indexed doctorId, uint256 timestamp);
    event AccessGranted(bytes32 indexed patientId, bytes32 indexed targetId, uint256 timestamp);
    event AccessRevoked(bytes32 indexed patientId, bytes32 indexed targetId, uint256 timestamp);
    event FamilyRequested(bytes32 indexed patientId, address indexed wallet, string relasi, uint256 timestamp);
    event FamilyGranted(bytes32 indexed patientId, address indexed wallet, string relasi, uint256 timestamp);
    event FamilyRequestRejected(bytes32 indexed patientId, address indexed wallet, uint256 timestamp);
    event FamilyRevoked(bytes32 indexed patientId, address indexed wallet, uint256 timestamp);

    // =====================================================
    // 5. CUSTOM ERROR
    // =====================================================
    error NotOwner();
    error NotAuthority();                       // "Validasi konsensus gagal - bukan authority"
    error InvalidInput(string field);           // "Input tidak valid"
    error InvalidAddress();
    error WalletAlreadyUsed();
    error PatientAlreadyRegistered();           // "Pasien sudah terdaftar"
    error EntityAlreadyRegistered();            // "Sudah terdaftar"
    error PatientNotFound();                    // "Pasien tidak ditemukan"
    error DoctorNotFound();                     // "Dokter tidak ditemukan / tidak valid"
    error EntityNotFound();                     // "ID tidak valid"
    error RecordNotFound();                     // "Record tidak ditemukan"
    error AccessDenied();                       // "Akses ditolak"
    error NotPatient();                         // "Hanya pasien boleh mengubah akses"
    error InvalidTarget();                      // "Target tidak valid"
    error AccessAlreadyActive();                // "Akses sudah aktif"
    error NoActiveAccess();                     // "Tidak ada akses aktif"
    error InvalidStatusTransition(RecordStatus from, RecordStatus to);
    error NoHistory();                          // "Belum ada riwayat"
    error NotMedicalStaff();                    // "Hanya dokter/RS terdaftar yang boleh mencatat"
    error InvalidHospital();                    // "RS tidak valid untuk dokter ini"
    error RequestAlreadyPending();              // "Permintaan sudah menunggu"
    error NoPendingRequest();                   // "Tidak ada permintaan"

    // =====================================================
    // 6. CONSTRUCTOR & MODIFIER
    // =====================================================
    constructor() ERC721("EHR Medical Record", "EHR") {
        owner = msg.sender;
        isAuthority[msg.sender] = true;
        emit AuthorityAdded(msg.sender);
    }

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    // Representasi pengecekan "Authority Node PoA" di level contract
    modifier onlyAuthority() {
        if (!isAuthority[msg.sender]) revert NotAuthority();
        _;
    }

    // =====================================================
    // 7. MANAJEMEN AUTHORITY
    // =====================================================
    function addAuthority(address _authority) external onlyOwner {
        if (_authority == address(0)) revert InvalidAddress();
        isAuthority[_authority] = true;
        emit AuthorityAdded(_authority);
    }

    function removeAuthority(address _authority) external onlyOwner {
        require(_authority != owner, "Owner tidak boleh dihapus");
        isAuthority[_authority] = false;
        emit AuthorityRemoved(_authority);
    }

    // =====================================================
    // A. REGISTRASI & IDENTITAS
    // =====================================================

    /// A1. registerPatient
    /// PERBAIKAN AUDIT (temuan F1): kontrak TIDAK lagi menerima data pribadi mentah. Argumen fungsi
    /// tersimpan permanen di calldata transaksi (publik), jadi yang dikirim hanya dua HASH berkunci
    /// yang dihitung backend: _nikHash = HMAC(kunci_rahasia, NIK) dan _profileHash = HMAC(kunci_rahasia, profil).
    /// Format NIK (16 digit) dan kelengkapan isian divalidasi backend sebelum hash dibuat.
    function registerPatient(address _wallet, bytes32 _nikHash, bytes32 _profileHash)
        external
        onlyAuthority
        returns (bytes32 patientId)
    {
        if (_wallet == address(0)) revert InvalidAddress();
        if (_nikHash == bytes32(0) || _profileHash == bytes32(0)) revert InvalidInput("hash kosong");

        if (nikRegistered[_nikHash]) revert PatientAlreadyRegistered();
        if (patientIdOf[_wallet] != bytes32(0) || entityIdOf[_wallet] != bytes32(0)) {
            revert WalletAlreadyUsed();
        }

        // patient_id = HASH(HMAC(NIK) + timestamp)
        patientId = keccak256(abi.encodePacked(_nikHash, block.timestamp));

        patients[patientId] = Patient({
            id: patientId,
            wallet: _wallet,
            nikHash: _nikHash,
            profileHash: _profileHash,
            registeredAt: block.timestamp
        });

        nikRegistered[_nikHash] = true;
        patientIdOf[_wallet] = patientId;

        emit PatientRegistered(patientId, _wallet, msg.sender, block.timestamp);
    }

    /// A2. registerDoctor / registerHospital (dibedakan lewat _role)
    function registerEntity(
        address _wallet,
        string calldata _nama,
        string calldata _nomorIzin,
        string calldata _detail,
        Role _role,
        bytes32 _hospitalId
    ) external onlyAuthority returns (bytes32 entityId) {
        if (_wallet == address(0)) revert InvalidAddress();
        if (_role != Role.DOCTOR && _role != Role.HOSPITAL) revert InvalidInput("role");
        _required(_nama, "nama");
        _required(_nomorIzin, "nomor_izin");
        _required(_detail, "spesialisasi/alamat_rs");

        // Dokter WAJIB dinaungi satu RS terverifikasi; RS tidak punya RS induk.
        if (_role == Role.DOCTOR) {
            Entity storage h = entities[_hospitalId];
            if (h.id == bytes32(0) || h.role != Role.HOSPITAL || !h.verified) revert InvalidHospital();
        } else if (_hospitalId != bytes32(0)) {
            revert InvalidHospital();
        }

        bytes32 licenseHash = keccak256(bytes(_nomorIzin));
        if (licenseRegistered[licenseHash]) revert EntityAlreadyRegistered();
        if (patientIdOf[_wallet] != bytes32(0) || entityIdOf[_wallet] != bytes32(0)) {
            revert WalletAlreadyUsed();
        }

        // entity_id = HASH(nomor_izin + timestamp)
        entityId = keccak256(abi.encodePacked(licenseHash, block.timestamp));

        entities[entityId] = Entity({
            id: entityId,
            wallet: _wallet,
            role: _role,
            nama: _nama,
            nomorIzin: _nomorIzin,
            detail: _detail,
            verified: true,   // didaftarkan & divalidasi authority = terverifikasi
            registeredAt: block.timestamp,
            hospitalId: _hospitalId
        });

        licenseRegistered[licenseHash] = true;
        entityIdOf[_wallet] = entityId;
        // SMT invarian 4: dokter selalu dinaungi RS (hospitalId != 0); RS tidak pernah punya RS induk (== 0)
        assert(_role != Role.DOCTOR || entities[entityId].hospitalId != bytes32(0));
        assert(_role != Role.HOSPITAL || entities[entityId].hospitalId == bytes32(0));

        emit EntityRegistered(entityId, _wallet, _role, msg.sender, block.timestamp);
    }

    // =====================================================
    // B. PENGELOLAAN REKAM MEDIS
    // =====================================================

    /// B1. createRecord - dipanggil LANGSUNG oleh dokter/RS (msg.sender), bukan Authority.
    /// Pembuat tidak bisa dipalsukan karena diambil dari msg.sender. Wajib ada izin akses pasien.
    /// Enkripsi dilakukan off-chain (backend). Contract hanya menerima HASH + referensi.
    function createRecord(
        bytes32 _patientId,
        bytes32 _dataHash,
        string calldata _offChainRef,
        string calldata _metadata
    ) external returns (uint256 recordId) {
        bytes32 creatorId = _staffIdOf(msg.sender);
        if (patients[_patientId].id == bytes32(0)) revert PatientNotFound();
        if (!_entityHasAccess(_patientId, creatorId)) revert AccessDenied();
        if (_dataHash == bytes32(0)) revert InvalidInput("data_hash");
        if (bytes(_offChainRef).length == 0) revert InvalidInput("offChainRef");

        // Ambil Token ID, lalu naikkan untuk token berikutnya
        recordId = nextTokenId;
        nextTokenId++;
        // SMT invarian 2a: penghitung naik tepat satu per rekam medis
        assert(nextTokenId == recordId + 1);

        records[recordId] = MedicalRecord({
            id: recordId,
            patientId: _patientId,
            doctorId: creatorId,
            metadata: _metadata,
            dataHash: _dataHash,
            offChainRef: _offChainRef,
            status: RecordStatus.ADDED,
            createdAt: block.timestamp,
            updatedAt: block.timestamp,
            hospitalId: _hospitalOf(creatorId)
        });

        patientRecordIds[_patientId].push(recordId);
        // SMT invarian 2b: rekam medis tersimpan di bawah ID-nya sendiri dan tercatat sebagai yang terakhir milik pasien
        assert(records[recordId].id == recordId);
        assert(patientRecordIds[_patientId][patientRecordIds[_patientId].length - 1] == recordId);

        // Tokenisasi: mint NFT ke wallet pasien (dilakukan terakhir, setelah semua state tersimpan)
        // _metadata menjadi tokenURI, jadi HARUS berisi info aman (non-sensitif)
        mint(patients[_patientId].wallet, recordId, _metadata);

        emit RecordCreated(recordId, _patientId, creatorId, _dataHash, block.timestamp);
    }

    /// Membuat NFT dan menyimpan metadata URI-nya (pola dari modul)
    function mint(address to, uint256 tokenId, string memory metadataURI) internal {
        _safeMint(to, tokenId);
        _setTokenURI(tokenId, metadataURI);
    }

    /// B2. updateRecordStatus - dipanggil LANGSUNG oleh dokter/RS yang punya akses.
    function updateRecordStatus(
        uint256 _recordId,
        RecordStatus _newStatus
    ) external {
        bytes32 staffId = _staffIdOf(msg.sender);
        MedicalRecord storage rec = records[_recordId];
        if (rec.id == 0) revert RecordNotFound();
        if (!_entityHasAccess(rec.patientId, staffId)) revert AccessDenied();

        RecordStatus current = rec.status;

        // Hanya boleh maju satu langkah: ADDED->DIAGNOSED->TREATED->DISCHARGED
        if (uint8(_newStatus) != uint8(current) + 1) {
            revert InvalidStatusTransition(current, _newStatus);
        }

        rec.status = _newStatus;
        rec.updatedAt = block.timestamp;
        // SMT invarian 1: status tidak pernah mundur/melompat; selalu tepat satu langkah dan tidak melewati DISCHARGED
        assert(uint8(rec.status) == uint8(current) + 1);
        assert(uint8(rec.status) <= uint8(RecordStatus.DISCHARGED));

        statusHistory[_recordId].push(StatusChange({
            previousStatus: current,
            newStatus: _newStatus,
            doctorId: staffId,
            timestamp: block.timestamp
        }));

        emit RecordStatusUpdated(_recordId, current, _newStatus, staffId, block.timestamp);
    }

    // =====================================================
    // C. KONTROL HAK AKSES (dipanggil langsung oleh wallet pasien)
    // =====================================================

    /// C1. grantAccess
    function grantAccess(bytes32 _patientId, bytes32 _targetId) external {
        if (patientIdOf[msg.sender] != _patientId || _patientId == bytes32(0)) revert NotPatient();
        if (patients[_patientId].id == bytes32(0)) revert PatientNotFound();
        if (entities[_targetId].id == bytes32(0)) revert InvalidTarget();
        if (accessActive[_patientId][_targetId]) revert AccessAlreadyActive();

        accessActive[_patientId][_targetId] = true;

        emit AccessGranted(_patientId, _targetId, block.timestamp);
    }

    /// C2. revokeAccess
    function revokeAccess(bytes32 _patientId, bytes32 _targetId) external {
        if (patientIdOf[msg.sender] != _patientId || _patientId == bytes32(0)) revert NotPatient();
        if (patients[_patientId].id == bytes32(0)) revert PatientNotFound();
        if (entities[_targetId].id == bytes32(0)) revert EntityNotFound();
        if (!accessActive[_patientId][_targetId]) revert NoActiveAccess();

        accessActive[_patientId][_targetId] = false;

        emit AccessRevoked(_patientId, _targetId, block.timestamp);
    }

    /// Akses efektif: izin untuk entitas itu sendiri, ATAU izin untuk RS yang menaunginya.
    function hasAccess(bytes32 _targetId, bytes32 _patientId) public view returns (bool) {
        return _entityHasAccess(_patientId, _targetId);
    }

    // -----------------------------------------------------
    // C3. KELUARGA (hanya baca). Semua dipanggil dari wallet pasien, kecuali requestFamilyAccess.
    // -----------------------------------------------------

    /// Pasien menunjuk wallet keluarga secara langsung (seperti mengisi formulir persetujuan umum).
    function grantFamily(address _wallet, string calldata _relasi) external {
        bytes32 pid = _callerPatient();
        if (_wallet == address(0) || _wallet == msg.sender) revert InvalidAddress();
        if (patientIdOf[_wallet] != bytes32(0) || entityIdOf[_wallet] != bytes32(0)) revert InvalidTarget();
        _requiredMax(_relasi, "relasi", 40);

        FamilyLink storage l = familyLinks[pid][_wallet];
        if (l.active) revert AccessAlreadyActive();
        l.active = true;
        l.pending = false;
        l.relasi = _relasi;
        l.updatedAt = block.timestamp;
        // SMT invarian 3: tautan keluarga tidak pernah active DAN pending sekaligus
        assert(!(l.active && l.pending));

        emit FamilyGranted(pid, _wallet, _relasi, block.timestamp);
    }

    /// Orang yang belum ada di daftar meminta izin. Pasien yang memutuskan (setujui/tolak).
    function requestFamilyAccess(bytes32 _patientId, string calldata _relasi) external {
        if (patients[_patientId].id == bytes32(0)) revert PatientNotFound();
        // Pasien, dokter, dan RS tidak boleh menjadi "keluarga" (satu wallet satu peran)
        if (patientIdOf[msg.sender] != bytes32(0) || entityIdOf[msg.sender] != bytes32(0)) revert InvalidTarget();
        _requiredMax(_relasi, "relasi", 40);

        FamilyLink storage l = familyLinks[_patientId][msg.sender];
        if (l.active) revert AccessAlreadyActive();
        if (l.pending) revert RequestAlreadyPending();
        l.pending = true;
        l.relasi = _relasi;
        l.updatedAt = block.timestamp;
        // SMT invarian 3: tautan keluarga tidak pernah active DAN pending sekaligus
        assert(!(l.active && l.pending));

        emit FamilyRequested(_patientId, msg.sender, _relasi, block.timestamp);
    }

    function approveFamilyRequest(address _wallet) external {
        bytes32 pid = _callerPatient();
        FamilyLink storage l = familyLinks[pid][_wallet];
        if (!l.pending) revert NoPendingRequest();
        l.pending = false;
        l.active = true;
        l.updatedAt = block.timestamp;
        // SMT invarian 3: tautan keluarga tidak pernah active DAN pending sekaligus
        assert(!(l.active && l.pending));

        emit FamilyGranted(pid, _wallet, l.relasi, block.timestamp);
    }

    function rejectFamilyRequest(address _wallet) external {
        bytes32 pid = _callerPatient();
        FamilyLink storage l = familyLinks[pid][_wallet];
        if (!l.pending) revert NoPendingRequest();
        l.pending = false;
        l.updatedAt = block.timestamp;
        // SMT invarian 3: tautan keluarga tidak pernah active DAN pending sekaligus
        assert(!(l.active && l.pending));

        emit FamilyRequestRejected(pid, _wallet, block.timestamp);
    }

    function revokeFamily(address _wallet) external {
        bytes32 pid = _callerPatient();
        FamilyLink storage l = familyLinks[pid][_wallet];
        if (!l.active) revert NoActiveAccess();
        l.active = false;
        l.updatedAt = block.timestamp;
        // SMT invarian 3: tautan keluarga tidak pernah active DAN pending sekaligus
        assert(!(l.active && l.pending));

        emit FamilyRevoked(pid, _wallet, block.timestamp);
    }

    /// Status tautan keluarga. Hanya pasien pemilik data atau wallet yang bersangkutan yang boleh melihat.
    function getFamilyLink(bytes32 _patientId, address _wallet) external view returns (FamilyLink memory) {
        if (patientIdOf[msg.sender] != _patientId && msg.sender != _wallet) revert AccessDenied();
        if (_patientId == bytes32(0)) revert PatientNotFound();
        return familyLinks[_patientId][_wallet];
    }

    // =====================================================
    // D. PEMBACAAN & RIWAYAT (caller = msg.sender)
    // =====================================================

    /// D1. getRecord - metadata + data_hash + offChainRef + status terakhir
    function getRecord(uint256 _recordId)
        external
        view
        returns (MedicalRecord memory)
    {
        MedicalRecord memory rec = records[_recordId];
        if (rec.id == 0) revert RecordNotFound();
        if (!_canReadRecord(rec, msg.sender)) revert AccessDenied();
        return rec;
    }

    /// Melihat pemilik NFT rekam medis (tokenId == recordId)
    /// Tidak memakai pembatasan akses: pemilik NFT memang publik di standar ERC-721.
    function getRecordOwner(uint256 _tokenId) public view returns (address) {
        if (records[_tokenId].id == 0) revert RecordNotFound();
        return ownerOf(_tokenId);
    }

    /// Verifikasi integritas: bandingkan hash data off-chain dengan hash on-chain.
    /// (Pengambilan data off-chain & dekripsi dilakukan backend.)
    function verifyRecordIntegrity(uint256 _recordId, bytes32 _offChainDataHash)
        external
        view
        returns (bool)
    {
        MedicalRecord storage rec = records[_recordId];
        if (rec.id == 0) revert RecordNotFound();
        if (!_canReadRecord(rec, msg.sender)) revert AccessDenied();
        return rec.dataHash == _offChainDataHash;
    }

    /// Riwayat perubahan status satu record
    function getStatusHistory(uint256 _recordId)
        external
        view
        returns (StatusChange[] memory)
    {
        MedicalRecord storage rec = records[_recordId];
        if (rec.id == 0) revert RecordNotFound();
        if (!_canReadRecord(rec, msg.sender)) revert AccessDenied();
        return statusHistory[_recordId];
    }

    /// D2. getPatientHistory - urut timestamp ASC (record ditambah berurutan).
    /// Pasien, keluarga, dan entitas berakses melihat SEMUA rekam medis pasien.
    /// RS pembuat tanpa izin aktif hanya melihat rekam medis yang dibuat di RS-nya.
    function getPatientHistory(bytes32 _patientId)
        external
        view
        returns (MedicalRecord[] memory)
    {
        if (patients[_patientId].id == bytes32(0)) revert PatientNotFound();

        bool full = _hasFullRead(_patientId, msg.sender);
        bytes32 hosp = full ? bytes32(0) : _hospitalOf(entityIdOf[msg.sender]);
        if (!full && hosp == bytes32(0)) revert AccessDenied();

        uint256[] storage ids = patientRecordIds[_patientId];
        uint256 n = 0;
        for (uint256 i = 0; i < ids.length; i++) {
            if (full || records[ids[i]].hospitalId == hosp) n++;
        }
        if (n == 0) {
            if (full) revert NoHistory();
            revert AccessDenied();
        }

        MedicalRecord[] memory history = new MedicalRecord[](n);
        uint256 k = 0;
        for (uint256 i = 0; i < ids.length; i++) {
            if (full || records[ids[i]].hospitalId == hosp) {
                history[k] = records[ids[i]];
                k++;
            }
        }
        return history;
    }

    // =====================================================
    // GETTER PENDUKUNG
    // =====================================================
    function getEntity(bytes32 _entityId) external view returns (Entity memory) {
        if (entities[_entityId].id == bytes32(0)) revert EntityNotFound();
        return entities[_entityId];
    }

    // =====================================================
    // INTERNAL
    // =====================================================

    // Validasi string wajib diisi
    function _required(string calldata _value, string memory _field) internal pure {
        if (bytes(_value).length == 0) revert InvalidInput(_field);
    }

    // Validasi string wajib diisi dan tidak lebih dari _max byte
    function _requiredMax(string calldata _value, string memory _field, uint256 _max) internal pure {
        if (bytes(_value).length == 0 || bytes(_value).length > _max) revert InvalidInput(_field);
    }

    // Pemanggil harus pasien terdaftar; mengembalikan patientId-nya
    function _callerPatient() internal view returns (bytes32 pid) {
        pid = patientIdOf[msg.sender];
        if (pid == bytes32(0)) revert NotPatient();
    }

    // Pemanggil harus dokter/RS terverifikasi; mengembalikan entityId-nya
    function _staffIdOf(address _caller) internal view returns (bytes32 eid) {
        eid = entityIdOf[_caller];
        Entity storage e = entities[eid];
        if (eid == bytes32(0) || !e.verified || (e.role != Role.DOCTOR && e.role != Role.HOSPITAL)) {
            revert NotMedicalStaff();
        }
    }

    // RS pemegang berkas: RS itu sendiri, atau RS yang menaungi dokter. 0x0 bila bukan entitas.
    function _hospitalOf(bytes32 _eid) internal view returns (bytes32) {
        Entity storage e = entities[_eid];
        if (e.role == Role.HOSPITAL) return _eid;
        if (e.role == Role.DOCTOR) return e.hospitalId;
        return bytes32(0);
    }

    // Izin untuk entitas itu sendiri, atau untuk RS yang menaunginya
    function _entityHasAccess(bytes32 _patientId, bytes32 _eid) internal view returns (bool) {
        if (_eid == bytes32(0)) return false;
        if (accessActive[_patientId][_eid]) return true;
        bytes32 h = entities[_eid].hospitalId;
        return h != bytes32(0) && accessActive[_patientId][h];
    }

    // Baca SEMUA rekam medis pasien: pasien sendiri, keluarga yang disetujui, atau entitas berakses
    function _hasFullRead(bytes32 _patientId, address _caller) internal view returns (bool) {
        if (_patientId == bytes32(0)) return false;
        if (patientIdOf[_caller] == _patientId) return true;
        if (familyLinks[_patientId][_caller].active) return true;
        return _entityHasAccess(_patientId, entityIdOf[_caller]);
    }

    // Baca SATU rekam medis: hak baca penuh, atau RS pemegang berkas (termasuk dokternya)
    function _canReadRecord(MedicalRecord memory _rec, address _caller) internal view returns (bool) {
        if (_hasFullRead(_rec.patientId, _caller)) return true;
        bytes32 h = _hospitalOf(entityIdOf[_caller]);
        return h != bytes32(0) && h == _rec.hospitalId;
    }
}
